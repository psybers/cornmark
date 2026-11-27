#!/usr/bin/env python3
"""Local labeling UI for the answer-grouping benchmark (issue #129).

Serves the gitignored answer crops over localhost and lets a human fill
``answer-labels.csv`` plus the manifest verdict columns
(``answer_kind``/``label_status``/``blank``/``verdict``) described in
``benchmarks/answer-grouping/README.md``.

Stdlib only — no third-party dependencies. Run from anywhere:

    python3 scripts/answer-grouping/label_crops.py \
        --crops-root benchmarks/answer-grouping/out \
        --labeler rdyer

Then open http://127.0.0.1:8777/ . Labels are saved incrementally:
every edit rewrites ``answer-labels.csv`` and the manifest CSV in the
dataset directory (atomic temp-file + rename). Re-running the server
resumes from those files.

Keyboard shortcuts (see the on-page help):
    [ ]        previous / next question
    h j        (or arrow keys) previous / next crop in the question
    b u x r    verdict: blank / unreadable / unsupported / readable
    1 2 3      answer kind: mc / short_answer / unknown
    Enter      in the class box: assign class and jump to next pending
    n          assign a fresh class id and advance
    s          toggle multi-select on the current crop
    p          mark crop pending again (clears the label)
    i          toggle the enhanced-ink variant (.<name>.ink.png,
               handwriting tinted dark red) on the main image AND
               thumbnails when extract_crops.py emitted one; missing
               variants fall back to the plain crop

Bulk labeling: check thumbnails (or shift+click for a range, or `s`
on the current crop) to select many crops, then "Apply panel values
to selected" posts the panel's verdict/kind/text/class to all of them
at once via /api/label-bulk. Bulk apply is restricted to one question
per request because equivalence class ids are question-namespaced; a
selection spanning questions is rejected with a message. Selections
persist in sessionStorage across questions and refresh.
"""

import argparse
import csv
import json
import os
import sys
import threading
from datetime import date
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

MANIFEST_NAME = "answer-crops-manifest.csv"
LABELS_NAME = "answer-labels.csv"
SPLITS_NAME = "splits.csv"

MANIFEST_FIELDS = [
    "dataset_version",
    "crop_id",
    "exam_id",
    "question_id",
    "question_title",
    "writer_id",
    "packet_ref",
    "page",
    "region",
    "crop_path",
    "answer_kind",
    "modality",
    "label_status",
    "blank",
    "verdict",
    "notes",
]

LABEL_FIELDS = [
    "dataset_version",
    "crop_id",
    "normalized_text",
    "option_set",
    "equivalence_class",
    "labeler",
    "labeled_at",
]

ANSWER_KINDS = ["mc", "short_answer", "unknown"]
VERDICTS = ["readable", "blank", "unreadable", "unsupported"]
# verdict -> manifest (blank, verdict, label_status) mapping
VERDICT_MAP = {
    "readable": ("false", "readable", "labeled"),
    "blank": ("true", "readable", "labeled"),
    "unreadable": ("", "unreadable", "labeled"),
    "unsupported": ("", "unsupported", "labeled"),
}
PENDING_MAP = ("", "", "pending")

INDEX_HTML = """<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<title>Answer-grouping labeler</title>
<style>
  :root { --bd:#ddd; --acc:#2563eb; --pend:#fef3c7; --held:#fee2e2; }
  * { box-sizing: border-box; }
  body { font: 14px/1.4 -apple-system, "Segoe UI", sans-serif; margin:0;
         display:flex; height:100vh; }
  #side { width:230px; overflow-y:auto; border-right:1px solid var(--bd);
          padding:8px; flex:none; }
  #side h2 { font-size:13px; margin:4px 0 8px; }
  .qbtn { display:block; width:100%; text-align:left; padding:4px 6px;
          border:1px solid transparent; background:none; cursor:pointer;
          border-radius:4px; font:inherit; }
  .qbtn:hover { background:#f1f5f9; }
  .qbtn.cur { border-color:var(--acc); background:#eff6ff; }
  .qbtn .cnt { float:right; color:#64748b; font-size:12px; }
  #main { flex:1; display:flex; flex-direction:column; min-width:0; }
  #bar { padding:8px 12px; border-bottom:1px solid var(--bd); display:flex;
         gap:10px; align-items:center; flex-wrap:wrap; }
  #bar .meta { color:#475569; }
  .badge { padding:1px 7px; border-radius:10px; font-size:12px;
           border:1px solid var(--bd); }
  .badge.held { background:var(--held); border-color:#fca5a5; }
  .badge.tune { background:#dcfce7; border-color:#86efac; }
  #work { flex:1; display:flex; min-height:0; }
  #imgpane { flex:1.2; overflow:auto; background:#52525b; display:flex;
             align-items:flex-start; justify-content:center; padding:12px; }
  #imgpane img { background:#fff; max-width:100%; image-rendering:auto;
                 box-shadow:0 1px 4px #0008; }
  #panel { width:340px; border-left:1px solid var(--bd); padding:12px;
           overflow-y:auto; flex:none; }
  #panel label { display:block; font-size:12px; color:#475569;
                 margin:10px 0 2px; }
  #panel input[type=text] { width:100%; padding:5px 7px; font:inherit;
                 border:1px solid var(--bd); border-radius:4px; }
  .btnrow { display:flex; flex-wrap:wrap; gap:6px; margin-top:8px; }
  button.act { padding:4px 9px; font:inherit; font-size:13px; cursor:pointer;
               border:1px solid var(--bd); border-radius:4px; background:#fff; }
  button.act.on { background:var(--acc); color:#fff; border-color:var(--acc); }
  button.act.warn.on { background:#b45309; border-color:#b45309; }
  .cls { display:inline-block; margin:2px 4px 2px 0; }
  #thumbs { display:flex; flex-wrap:wrap; gap:4px; padding:8px 12px;
            border-top:1px solid var(--bd); height:195px; overflow-y:auto;
            flex:none; }
  #thumbgrip { height:8px; flex:none; cursor:ns-resize; }
  #thumbgrip:hover { background:#e2e8f0; }
  #thumbs .thumb { position:relative; display:inline-block; }
  #thumbs img { height:56px; border:2px solid transparent; cursor:pointer;
                background:#fff; display:block; }
  #thumbs img.cur { border-color:var(--acc); }
  #thumbs img.done { border-color:#22c55e; }
  #thumbs img.pending { border-color:#f59e0b; }
  #thumbs .thumb.sel img { outline:3px solid #b45309; outline-offset:-3px; }
  #thumbs input[type=checkbox] { position:absolute; top:2px; left:2px;
                z-index:1; margin:0; cursor:pointer; width:26px; height:26px;
                accent-color:var(--acc); }
  #pendflt { display:flex; align-items:center; gap:5px; font-size:13px;
             cursor:pointer; }
  #pendflt input[type=checkbox] { width:18px; height:18px; margin:0;
             cursor:pointer; accent-color:var(--acc); }
  #bulk { display:flex; gap:8px; align-items:center; flex-wrap:wrap;
          padding:6px 12px; border-top:1px solid var(--bd);
          background:#fffbeb; font-size:13px; }
  #bulk .meta { color:#475569; font-size:12px; }
  #bulk button.act { padding:3px 8px; font-size:12px; }
  #bulk button.act:disabled { opacity:.45; cursor:default; }
  #help { font-size:11px; color:#64748b; padding:4px 12px;
          border-top:1px solid var(--bd); }
  kbd { background:#f1f5f9; border:1px solid var(--bd); border-radius:3px;
        padding:0 4px; font-size:11px; }
  #prog { font-weight:600; }
</style>
</head>
<body>
<div id="side">
  <h2>Questions <span id="prog"></span></h2>
  <div id="qlist"></div>
</div>
<div id="main">
  <div id="bar">
    <strong id="qtitle"></strong>
    <span class="meta" id="cmeta"></span>
    <span class="badge" id="split"></span>
    <span class="badge" id="status"></span>
  </div>
  <div id="work">
    <div id="imgpane"><img id="crop" alt="answer crop"></div>
    <div id="panel">
      <label>Labeler</label>
      <input type="text" id="labeler" placeholder="initials / id">
      <label>normalized_text (short answer canonical text)</label>
      <input type="text" id="ntext">
      <label>option_set (MC, ;-separated e.g. B or B;C)</label>
      <input type="text" id="oset">
      <label>equivalence_class</label>
      <input type="text" id="eclass" list="classes" placeholder="q12-c1">
      <datalist id="classes"></datalist>
      <div class="btnrow" id="classbtns"></div>
      <label>answer_kind</label>
      <div class="btnrow" id="kindbtns"></div>
      <label>verdict</label>
      <div class="btnrow" id="verdbtns"></div>
      <div class="btnrow">
        <button class="act" id="savebtn">Save &amp; next pending</button>
        <button class="act warn" id="pendbtn">Mark pending</button>
      </div>
      <div class="meta" id="saved" style="margin-top:8px;font-size:12px"></div>
    </div>
  </div>
  <div id="bulk">
    <strong id="selcount">selected: 0</strong>
    <button class="act" id="selall">all in question</button>
    <button class="act" id="selnone">clear</button>
    <button class="act" id="applybtn">Apply panel values to selected</button>
    <span class="meta" id="bulkmsg"></span>
    <label id="pendflt" title="show only crops that still need a verdict"><input type="checkbox" id="pendonly"> needs judgment</label>
    <label id="inkflt" title="show the student-ink enhanced variant (handwriting tinted dark red) when extract_crops.py emitted a .ink.png beside the crop"><input type="checkbox" id="inktgl"> enhanced ink</label>
    <span class="meta" id="viscount"></span>
  </div>
  <div id="thumbgrip" title="drag to resize thumbnail pane"></div>
  <div id="thumbs"></div>
  <div id="help">
    <kbd>[</kbd><kbd>]</kbd> question &middot;
    <kbd>&larr;</kbd><kbd>&rarr;</kbd>/<kbd>h</kbd><kbd>j</kbd> crop &middot;
    <kbd>b</kbd> blank <kbd>u</kbd> unreadable <kbd>x</kbd> unsupported
    <kbd>r</kbd> readable &middot;
    <kbd>1</kbd> mc <kbd>2</kbd> short <kbd>3</kbd> unknown &middot;
    <kbd>Enter</kbd> class→next &middot; <kbd>n</kbd> new class &middot;
    <kbd>s</kbd> select crop &middot; <kbd>p</kbd> pending &middot;
    <kbd>i</kbd> enhanced ink &middot;
    checkbox / shift+click thumbnails = multi-select, then
    &ldquo;Apply panel values&rdquo; labels all selected at once &middot;
    &ldquo;needs judgment&rdquo; filter hides already-labeled crops
  </div>
</div>
<script>
let Q = null;            // current question payload
let crops = [];          // crops in current question
let cur = 0;             // index into crops
let labeler = localStorage.getItem('ag_labeler') || '';
// multi-select state: crop_ids persist across questions/refresh
let sel = new Set();
try {
  sel = new Set(JSON.parse(sessionStorage.getItem('ag_sel') || '[]'));
} catch (e) { sel = new Set(); }
let lastThumb = -1;       // position in the visible list for shift+click
let pendingOnly = localStorage.getItem('ag_pending_only') === '1';
// enhanced-ink variant toggle: extract_crops.py writes <name>.ink.png
// beside each crop when the ink enhancer produced one
let ink = localStorage.getItem('ag_ink') === '1';
// bulk-staging: while crops are selected the panel edits stage values
// for "Apply panel values to selected" instead of autosaving the
// previewed crop. staged mirrors {answer_kind, verdict, blank} and
// survives preview switches; the text inputs already live in the DOM.
let staged = null;

const $ = id => document.getElementById(id);
$('labeler').value = labeler;
$('labeler').onchange = e => {
  labeler = e.target.value.trim();
  localStorage.setItem('ag_labeler', labeler);
};

// ---- resizable thumbnail pane ---------------------------------------
// default 195px (~50% taller than the old 130px max-height); drag the
// #thumbgrip strip above #thumbs, height persists in localStorage
const thumbsEl = $('thumbs');
function setThumbH(h) {
  h = Math.max(60, Math.min(600, Math.round(h)));
  thumbsEl.style.height = h + 'px';
}
const savedThumbH = parseInt(localStorage.getItem('ag_thumb_h') || '', 10);
setThumbH(isNaN(savedThumbH) ? 195 : savedThumbH);
$('thumbgrip').addEventListener('mousedown', e => {
  e.preventDefault();
  const startY = e.clientY, startH = thumbsEl.offsetHeight;
  document.body.style.userSelect = 'none';
  const move = ev => setThumbH(startH + (startY - ev.clientY));
  const up = () => {
    document.body.style.userSelect = '';
    localStorage.setItem('ag_thumb_h', thumbsEl.offsetHeight);
    document.removeEventListener('mousemove', move);
    document.removeEventListener('mouseup', up);
  };
  document.addEventListener('mousemove', move);
  document.addEventListener('mouseup', up);
});

async function api(path, opts) {
  const r = await fetch(path, opts);
  if (!r.ok) throw new Error(await r.text());
  return r.json();
}

async function loadQuestions() {
  const qs = await api('/api/questions');
  $('prog').textContent = qs.done + '/' + qs.total + ' labeled';
  const el = $('qlist'); el.innerHTML = '';
  for (const q of qs.questions) {
    const b = document.createElement('button');
    b.className = 'qbtn' + (Q && Q.question_id === q.question_id ? ' cur' : '');
    b.innerHTML = '<span class="cnt">' + q.done + '/' + q.total + '</span>' +
                  q.question_title;
    b.onclick = () => loadQuestion(q.question_id);
    el.appendChild(b);
  }
}

async function loadQuestion(qid) {
  Q = await api('/api/question/' + qid);
  crops = Q.crops;
  // jump to first pending crop, else first
  cur = crops.findIndex(c => c.status === 'pending');
  if (cur < 0) cur = 0;
  syncStage();
  renderAll();
  await loadQuestions();
}

function crop() { return crops[cur]; }

// crop_path -> the .ink.png sibling when the ink toggle is on
function imgPath(cropPath) {
  return ink ? cropPath.replace(/\.png$/, '.ink.png') : cropPath;
}
// set an <img> to the ink variant, falling back to the plain crop when
// no enhanced file exists (404) — never leaves a broken image
function setCropImg(imgEl, cropPath, w) {
  const qs = w ? ('&w=' + w) : '';
  const primary = imgPath(cropPath);
  imgEl.onerror = () => {
    imgEl.onerror = null;
    if (primary !== cropPath)
      imgEl.src = '/img?path=' + encodeURIComponent(cropPath) + qs;
  };
  imgEl.src = '/img?path=' + encodeURIComponent(primary) + qs;
}
function toggleInk() {
  ink = !ink;
  localStorage.setItem('ag_ink', ink ? '1' : '0');
  $('inktgl').checked = ink;
  renderAll();
}

// keep `staged` in sync with the selection: non-null iff sel.size > 0,
// initialized from the previewed crop's current values. Also toggles
// single-crop Save/Pending buttons off while bulk staging is active.
function syncStage() {
  if (sel.size > 0) {
    if (!staged) {
      const c = crop();
      staged = c ? {answer_kind: c.answer_kind || '',
                    verdict: c.verdict || '', blank: !!c.blank} : null;
    }
  } else {
    staged = null;
  }
  const bulk = sel.size > 0;
  const tip = 'disabled while crops are selected — use Apply or clear the selection';
  $('savebtn').disabled = bulk;
  $('pendbtn').disabled = bulk;
  $('savebtn').title = bulk ? tip : '';
  $('pendbtn').title = bulk ? tip : '';
}
function panelKind() {
  if (staged) return staged.answer_kind;
  const c = crop(); return c ? (c.answer_kind || '') : '';
}
function panelVerdict() {
  if (staged) return staged.verdict;
  const c = crop(); return c ? (c.verdict || '') : '';
}

function renderAll() {
  const c = crop(); if (!c) return;
  $('qtitle').textContent = Q.question_title + ' (q' + Q.question_id + ')';
  $('cmeta').textContent = c.crop_id + ' · ' + c.writer_id + ' · ' +
    c.packet_ref + ' p' + c.page;
  const sp = $('split'); sp.textContent = c.split;
  sp.className = 'badge ' + c.split;
  const st = $('status');
  st.textContent = c.status === 'pending' ? 'pending' :
    (c.verdict || c.status);
  st.className = 'badge' + (c.status === 'pending' ? '' : ' held');
  setCropImg($('crop'), c.crop_path);
  if (!staged) {
    $('ntext').value = c.normalized_text || '';
    $('oset').value = c.option_set || '';
    $('eclass').value = c.equivalence_class || '';
  }
  renderClasses(); renderKinds(); renderVerdicts(); renderThumbs();
  loadQuestions();
}

function renderClasses() {
  const dl = $('classes'); dl.innerHTML = '';
  const bb = $('classbtns'); bb.innerHTML = '';
  for (const cl of Q.classes) {
    const o = document.createElement('option'); o.value = cl.id; dl.appendChild(o);
    const b = document.createElement('button');
    b.className = 'act cls';
    b.textContent = cl.id + ' (' + cl.count + ')';
    b.onclick = () => { $('eclass').value = cl.id; if (!staged) save(); };
    bb.appendChild(b);
  }
  const nb = document.createElement('button');
  nb.className = 'act cls'; nb.textContent = '+ new class';
  nb.onclick = () => { $('eclass').value = Q.next_class; if (!staged) save(); };
  bb.appendChild(nb);
}

function renderKinds() {
  const bb = $('kindbtns'); bb.innerHTML = '';
  for (const k of ['mc','short_answer','unknown']) {
    const b = document.createElement('button');
    b.className = 'act' + (panelKind() === k ? ' on' : '');
    b.textContent = k === 'short_answer' ? 'short answer' : k;
    b.onclick = () => setField('answer_kind', k);
    bb.appendChild(b);
  }
}

function renderVerdicts() {
  const bb = $('verdbtns'); bb.innerHTML = '';
  const order = ['readable','blank','unreadable','unsupported'];
  for (const v of order) {
    const b = document.createElement('button');
    b.className = 'act' + (panelVerdict() === v ? ' on' : '') +
      (v === 'blank' || v === 'unreadable' || v === 'unsupported' ? ' warn' : '');
    b.textContent = v;
    b.onclick = () => setVerdict(v);
    bb.appendChild(b);
  }
}

// "needs judgment" = the same unlabeled state the pending tracker and
// thumbnail 'pending'/'done' classes use: status pending or no verdict
function needsJudgment(c) {
  return c.status === 'pending' || !c.verdict;
}
// indices into `crops` that are currently displayed (all, or pending only)
function visList() {
  const out = [];
  for (let i = 0; i < crops.length; i++)
    if (!pendingOnly || needsJudgment(crops[i])) out.push(i);
  return out;
}
function updateVisCount() {
  $('viscount').textContent = pendingOnly ?
    'showing ' + visList().length + ' of ' + crops.length : '';
}
// move `cur` within the visible list; no wraparound (matches old keys)
function stepCrop(d) {
  const vis = visList();
  if (!vis.length) return;
  const pos = vis.indexOf(cur);
  if (pos >= 0) {
    const n = pos + d;
    if (n >= 0 && n < vis.length) { cur = vis[n]; renderAll(); }
    return;
  }
  // current crop is hidden by the filter: nearest visible in direction d
  let pick = -1;
  for (const v of vis) {
    if (d > 0 && v > cur) { pick = v; break; }
    if (d < 0 && v < cur) pick = v;
  }
  if (pick < 0) pick = vis[d > 0 ? 0 : vis.length - 1];
  cur = pick; renderAll();
}
// first visible index after `i` (wraps to first visible); -1 if none
function nextVisibleAfter(i) {
  const vis = visList();
  for (const v of vis) if (v > i) return v;
  return vis.length ? vis[0] : -1;
}
// if the filter is on and the current crop no longer needs judgment,
// move to the next visible crop; returns true when `cur` changed
function ensureVisible() {
  if (!pendingOnly || !crop() || needsJudgment(crop())) return false;
  const n = nextVisibleAfter(cur);
  if (n < 0) return false;
  cur = n;
  return true;
}

function renderThumbs() {
  const t = $('thumbs'); t.innerHTML = '';
  const vis = visList();
  vis.forEach((ci, vi) => {
    const c = crops[ci];
    const wrap = document.createElement('span');
    wrap.className = 'thumb' + (sel.has(c.crop_id) ? ' sel' : '');
    const box = document.createElement('input');
    box.type = 'checkbox';
    box.checked = sel.has(c.crop_id);
    box.title = 'select ' + c.crop_id;
    box.onclick = e => { e.stopPropagation(); toggleSel(c.crop_id); };
    const img = document.createElement('img');
    setCropImg(img, c.crop_path, 120);
    img.className = c.status === 'pending' ? 'pending' : 'done';
    if (ci === cur) img.classList.add('cur');
    img.title = c.crop_id + ' ' + c.writer_id + ' [' + c.split + ']' +
      (sel.has(c.crop_id) ? ' (selected)' : '');
    img.onclick = e => {
      if (e.shiftKey && lastThumb >= 0) {
        const [a, b] = [Math.min(lastThumb, vi), Math.max(lastThumb, vi)];
        for (let j = a; j <= b; j++) sel.add(crops[vis[j]].crop_id);
        saveSel();
      }
      lastThumb = vi;
      cur = ci; renderAll();
    };
    wrap.appendChild(box); wrap.appendChild(img);
    t.appendChild(wrap);
  });
  updateVisCount();
  renderSelBar();
}

function toggleSel(cid) {
  if (sel.has(cid)) sel.delete(cid); else sel.add(cid);
  saveSel();
}

function saveSel() {
  sessionStorage.setItem('ag_sel', JSON.stringify([...sel]));
  syncStage();
  renderSelBar();
  renderThumbs();
  renderKinds();
  renderVerdicts();
}

function renderSelBar() {
  const here = crops.filter(c => sel.has(c.crop_id)).length;
  $('selcount').textContent = 'selected: ' + sel.size +
    (sel.size ? ' (' + here + ' in this question)' : '');
  const btn = $('applybtn');
  const spans = sel.size > here;
  btn.disabled = sel.size === 0 || spans;
  $('bulkmsg').textContent = spans ?
    'selection spans multiple questions — bulk apply works within one question' :
    (staged ?
      'bulk mode: panel values stage for the selected crops — clear the selection to edit this crop alone' :
      (sel.size ? 'applies the panel verdict/kind/text/class to all selected' : ''));
}

$('selall').onclick = () => {
  for (const c of crops) sel.add(c.crop_id);
  saveSel();
};
$('selnone').onclick = () => { sel.clear(); saveSel(); };

$('pendonly').checked = pendingOnly;
$('pendonly').onchange = e => {
  pendingOnly = e.target.checked;
  localStorage.setItem('ag_pending_only', pendingOnly ? '1' : '0');
  ensureVisible();
  renderAll();
};

$('inktgl').checked = ink;
$('inktgl').onchange = () => toggleInk();

async function applyBulk() {
  const here = crops.filter(c => sel.has(c.crop_id)).map(c => c.crop_id);
  if (here.length === 0 || here.length !== sel.size) {
    $('bulkmsg').textContent =
      'selection spans multiple questions — bulk apply works within one question';
    return;
  }
  const c = crop();
  const p = {
    crop_ids: here,
    answer_kind: staged ? (staged.answer_kind || 'unknown')
                        : (c && c.answer_kind ? c.answer_kind : 'unknown'),
    verdict: staged ? staged.verdict : (c ? (c.verdict || '') : ''),
    blank: staged ? !!staged.blank : !!(c && c.blank),
    normalized_text: $('ntext').value.trim(),
    option_set: $('oset').value.trim(),
    equivalence_class: $('eclass').value.trim(),
    labeler: labeler,
  };
  try {
    const r = await api('/api/label-bulk', {
      method: 'POST', headers: {'Content-Type':'application/json'},
      body: JSON.stringify(p)
    });
    const ok = r.results.filter(x => x.ok).length;
    const bad = r.results.filter(x => !x.ok);
    for (const v of r.crops) {
      const t = crops.find(c => c.crop_id === v.crop_id);
      if (t) Object.assign(t, v);
    }
    if (r.question) { Q.classes = r.question.classes;
                      Q.next_class = r.question.next_class; }
    sel.clear();
    sessionStorage.setItem('ag_sel', '[]');
    staged = null;
    syncStage();
    $('bulkmsg').textContent = 'applied to ' + ok + ' crop(s)' +
      (bad.length ? '; failed: ' + bad.map(b => b.crop_id).join(', ') : '');
    $('saved').textContent = 'bulk saved ' + new Date().toLocaleTimeString();
    ensureVisible();
    renderAll(); loadQuestions();
  } catch (e) {
    $('bulkmsg').textContent = 'bulk apply failed: ' + e;
  }
}
$('applybtn').onclick = applyBulk;

function setField(field, val) {
  if (staged) { staged[field] = val; renderKinds(); return; }
  const c = crop(); c[field] = val;
  save();
}

function setVerdict(v) {
  if (staged) {
    staged.verdict = v; staged.blank = (v === 'blank');
    renderVerdicts(); return;
  }
  const c = crop();
  if (v === 'readable') { c.verdict = 'readable'; c.blank = false; }
  else if (v === 'blank') { c.verdict = 'readable'; c.blank = true; }
  else { c.verdict = v; c.blank = false; }
  save();
}

function payload() {
  const c = crop();
  return {
    crop_id: c.crop_id,
    answer_kind: c.answer_kind || 'unknown',
    verdict: c.verdict || '',
    blank: !!c.blank,
    normalized_text: $('ntext').value.trim(),
    option_set: $('oset').value.trim(),
    equivalence_class: $('eclass').value.trim(),
    labeler: labeler,
  };
}

async function save(advance) {
  const c = crop(); if (!c) return;
  const p = payload();
  if (p.verdict === '' && p.answer_kind === 'unknown' &&
      !p.normalized_text && !p.option_set && !p.equivalence_class &&
      !labeler) {
    $('saved').textContent = 'nothing to save'; return;
  }
  try {
    const r = await api('/api/label', {
      method: 'POST', headers: {'Content-Type':'application/json'},
      body: JSON.stringify(p)
    });
    // reflect server state back into local crop
    Object.assign(c, r.crop);
    Q.classes = r.classes; Q.next_class = r.next_class;
    $('saved').textContent = 'saved ' + new Date().toLocaleTimeString();
    renderClasses(); renderKinds(); renderVerdicts(); renderThumbs();
    if (advance) advancePending();
    else if (ensureVisible()) renderAll();
    loadQuestions();
  } catch (e) { $('saved').textContent = 'save failed: ' + e; }
}

function advancePending() {
  const n = crops.findIndex((c,i) => i > cur && needsJudgment(c));
  if (n >= 0) { cur = n; renderAll(); return; }
  // wrap: first pending anywhere
  const m = crops.findIndex(needsJudgment);
  if (m >= 0 && m !== cur) { cur = m; renderAll(); }
}

$('savebtn').onclick = () => save(true);
$('pendbtn').onclick = async () => {
  await api('/api/pending', {method:'POST',
    headers:{'Content-Type':'application/json'},
    body: JSON.stringify({crop_id: crop().crop_id})});
  sel.delete(crop().crop_id);
  sessionStorage.setItem('ag_sel', JSON.stringify([...sel]));
  const r = await api('/api/question/' + Q.question_id);
  Q = r; crops = r.crops;
  cur = crops.findIndex(c => c.crop_id === crop().crop_id);
  renderAll(); loadQuestions();
};
$('ntext').onkeydown = e => { if (e.key === 'Enter') { $('eclass').focus(); } };
$('eclass').onkeydown = e => {
  if (e.key === 'Enter') { if (staged) applyBulk(); else save(true); }
};
$('oset').onkeydown = e => { if (e.key === 'Enter') $('eclass').focus(); };

document.addEventListener('keydown', e => {
  if (/INPUT|TEXTAREA/.test(e.target.tagName)) return;
  const c = crop(); if (!c) return;
  const k = e.key;
  if (k === '[') { navQuestion(-1); }
  else if (k === ']') { navQuestion(1); }
  else if (k === 'ArrowLeft' || k === 'h') { stepCrop(-1); }
  else if (k === 'ArrowRight' || k === 'j' || k === 'l') { stepCrop(1); }
  else if (k === 'b') setVerdict('blank');
  else if (k === 'u') setVerdict('unreadable');
  else if (k === 'x') setVerdict('unsupported');
  else if (k === 'r') setVerdict('readable');
  else if (k === '1') setField('answer_kind','mc');
  else if (k === '2') setField('answer_kind','short_answer');
  else if (k === '3') setField('answer_kind','unknown');
  else if (k === 'n') { $('eclass').value = Q.next_class;
                        if (!staged) save(true); }
  else if (k === 's') { toggleSel(c.crop_id); }
  else if (k === 'i') { toggleInk(); }
  else if (k === 'p') $('pendbtn').click();
  else if (k === 'Enter') { $('eclass').focus(); }
});

async function navQuestion(d) {
  const qs = await api('/api/questions');
  const ids = qs.questions.map(q => q.question_id);
  const i = ids.indexOf(Q.question_id);
  const j = Math.min(Math.max(i + d, 0), ids.length - 1);
  if (j !== i) loadQuestion(ids[j]);
}

// boot: pick first question with pending work, else first
(async () => {
  const qs = await api('/api/questions');
  const first = qs.questions.find(q => q.done < q.total) || qs.questions[0];
  if (first) loadQuestion(first.question_id);
})();
</script>
</body>
</html>
"""


def read_csv(path):
    with open(path, newline="", encoding="utf-8") as f:
        return list(csv.DictReader(f))


def write_csv_atomic(path, fields, rows):
    tmp = Path(str(path) + ".tmp")
    with open(tmp, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=fields)
        w.writeheader()
        for r in rows:
            w.writerow({k: r.get(k, "") for k in fields})
    os.replace(tmp, path)


class LabelStore:
    """Owns manifest + labels CSV state; all writes go through here."""

    def __init__(self, dataset_dir):
        self.dir = Path(dataset_dir)
        self.manifest_path = self.dir / MANIFEST_NAME
        self.labels_path = self.dir / LABELS_NAME
        self.lock = threading.Lock()
        self.manifest = read_csv(self.manifest_path)
        self.labels = {r["crop_id"]: r for r in read_csv(self.labels_path)}
        splits_path = self.dir / SPLITS_NAME
        self.splits = {}
        if splits_path.exists():
            for r in read_csv(splits_path):
                self.splits[r["writer_id"]] = r["split"]
        self._index()

    def _index(self):
        self.by_crop = {r["crop_id"]: r for r in self.manifest}
        # question -> ordered crop ids (manifest order is stable)
        self.questions = {}
        for r in self.manifest:
            self.questions.setdefault(r["question_id"], []).append(r)

    # ---- derived per-crop label view ---------------------------------

    def crop_view(self, row):
        cid = row["crop_id"]
        lab = self.labels.get(cid)
        status = row["label_status"] or "pending"
        if status == "pending" and not lab:
            view = {
                "crop_id": cid,
                "crop_path": row["crop_path"],
                "writer_id": row["writer_id"],
                "packet_ref": row["packet_ref"],
                "page": row["page"],
                "split": self.splits.get(row["writer_id"], "?"),
                "status": "pending",
                "answer_kind": "",
                "verdict": "",
                "blank": False,
                "normalized_text": "",
                "option_set": "",
                "equivalence_class": "",
            }
            return view
        # reviewed: manifest carries kind/verdict, labels csv the rest
        view = {
            "crop_id": cid,
            "crop_path": row["crop_path"],
            "writer_id": row["writer_id"],
            "packet_ref": row["packet_ref"],
            "page": row["page"],
            "split": self.splits.get(row["writer_id"], "?"),
            "status": "pending" if status == "pending" else "labeled",
            "answer_kind": row.get("answer_kind", ""),
            "verdict": row.get("verdict", ""),
            "blank": row.get("blank", "") == "true",
            "normalized_text": (lab or {}).get("normalized_text", ""),
            "option_set": (lab or {}).get("option_set", ""),
            "equivalence_class": (lab or {}).get("equivalence_class", ""),
        }
        if view["verdict"] == "readable" and view["blank"]:
            view["verdict"] = "blank"
        return view

    def question_payload(self, qid):
        rows = self.questions.get(qid, [])
        crops = [self.crop_view(r) for r in rows]
        classes = {}
        for c in crops:
            ec = c["equivalence_class"]
            if ec:
                classes[ec] = classes.get(ec, 0) + 1
        ordered = sorted(classes.items())
        next_n = 1
        prefix = f"q{qid}-c"
        for cid_class, _ in ordered:
            if cid_class.startswith(prefix):
                try:
                    next_n = max(next_n, int(cid_class[len(prefix) :]) + 1)
                except ValueError:
                    pass
        title = rows[0]["question_title"] if rows else qid
        return {
            "question_id": qid,
            "question_title": title,
            "crops": crops,
            "classes": [{"id": k, "count": v} for k, v in ordered],
            "next_class": f"{prefix}{next_n}",
        }

    def questions_summary(self):
        out = []
        total_done = total = 0
        for qid, rows in self.questions.items():
            done = sum(
                1
                for r in rows
                if (r["label_status"] or "pending") != "pending"
                or r["crop_id"] in self.labels
            )
            total_done += done
            total += len(rows)
            out.append(
                {
                    "question_id": qid,
                    "question_title": rows[0]["question_title"],
                    "done": done,
                    "total": len(rows),
                }
            )
        out.sort(
            key=lambda q: (
                int(q["question_id"])
                if q["question_id"].isdigit()
                else q["question_id"]
            )
        )
        return {"questions": out, "done": total_done, "total": total}

    # ---- writes -------------------------------------------------------

    def _apply_label(self, row, fields):
        """Mutate one manifest row + labels entry in memory.

        Caller must hold ``self.lock`` and call ``_write_csvs`` after
        applying the batch. Raises ValueError before mutating on
        invalid input, so a failed row leaves state untouched.
        """
        crop_id = row["crop_id"]
        verdict = fields.get("verdict", "")
        # the UI sends verdict="readable" + blank=true for blank crops
        if fields.get("blank") in (True, "true", "1") and verdict in (
            "",
            "readable",
        ):
            verdict = "blank"
        if verdict != "" and verdict not in VERDICTS:
            raise ValueError(f"unknown verdict: {verdict!r}")
        kind = fields.get("answer_kind", "unknown")
        labeler = (fields.get("labeler") or "").strip()
        ntext = (fields.get("normalized_text") or "").strip()
        oset = (fields.get("option_set") or "").strip()
        eclass = (fields.get("equivalence_class") or "").strip()

        if (
            verdict == ""
            and kind == "unknown"
            and not any([ntext, oset, eclass])
            and not labeler
        ):
            # nothing recorded -> treat as pending reset only if asked
            pass

        blank, verd, status = VERDICT_MAP.get(verdict, PENDING_MAP)

        # A crop is "labeled" once it has a verdict OR content.
        has_content = bool(ntext or oset or eclass)
        if verd == "" and has_content:
            verd = "readable"
            blank = "false"
            status = "labeled"
        if verd == "" and kind != "unknown":
            verd = "readable"
            blank = "false"
            status = "labeled"

        if status == "pending":
            row["answer_kind"] = ""
            row["label_status"] = "pending"
            row["blank"] = ""
            row["verdict"] = ""
            self.labels.pop(crop_id, None)
        else:
            row["answer_kind"] = kind if kind in ANSWER_KINDS else "unknown"
            row["label_status"] = "labeled"
            row["blank"] = blank
            row["verdict"] = verd
            self.labels[crop_id] = {
                "dataset_version": row["dataset_version"],
                "crop_id": crop_id,
                "normalized_text": ntext,
                "option_set": oset,
                "equivalence_class": eclass,
                "labeler": labeler or "unlabeled",
                "labeled_at": date.today().isoformat(),
            }
        return self.crop_view(row)

    def _write_csvs(self):
        write_csv_atomic(self.manifest_path, MANIFEST_FIELDS, self.manifest)
        # keep labels csv in manifest order for stable diffs
        ordered = [
            self.labels[r["crop_id"]]
            for r in self.manifest
            if r["crop_id"] in self.labels
        ]
        write_csv_atomic(self.labels_path, LABEL_FIELDS, ordered)

    def save_label(self, crop_id, fields):
        """Persist one crop's label. Returns the fresh crop view."""
        with self.lock:
            row = self.by_crop.get(crop_id)
            if row is None:
                raise KeyError(crop_id)
            view = self._apply_label(row, fields)
            self._write_csvs()
            return view

    def save_labels_bulk(self, crop_ids, fields):
        """Persist one shared label across many crops.

        Bulk apply is restricted to a single question: equivalence
        class ids are namespaced per question (``q<qid>-c<n>``), so a
        class id is only meaningful inside its own question's crop
        set. Returns ``{"results": [...], "crops": [...]}`` with a
        per-row ok/error outcome; unknown crop ids fail per row while
        a cross-question selection or bad verdict fails the whole
        request (ValueError) before anything is written.
        """
        with self.lock:
            rows = []
            results = []
            for cid in crop_ids:
                row = self.by_crop.get(cid)
                if row is None:
                    results.append(
                        {"crop_id": cid, "ok": False,
                         "error": "unknown crop_id"}
                    )
                else:
                    rows.append(row)
            qids = {r["question_id"] for r in rows}
            if len(qids) > 1:
                raise ValueError(
                    "bulk apply requires all selected crops to belong "
                    "to the same question"
                )
            # validate the shared verdict once so a bad value fails the
            # request before any row is touched
            verdict = fields.get("verdict", "")
            if fields.get("blank") in (True, "true", "1") and verdict in (
                "",
                "readable",
            ):
                verdict = "blank"
            if verdict != "" and verdict not in VERDICTS:
                raise ValueError(f"unknown verdict: {verdict!r}")
            views = []
            applied = set()
            for row in rows:
                try:
                    views.append(self._apply_label(row, fields))
                except ValueError as e:
                    results.append(
                        {"crop_id": row["crop_id"], "ok": False,
                         "error": str(e)}
                    )
                else:
                    applied.add(row["crop_id"])
            if views:
                self._write_csvs()
            # report results in request order, successes included
            ordered_results = []
            for cid in crop_ids:
                if cid in applied:
                    ordered_results.append({"crop_id": cid, "ok": True})
                elif any(r["crop_id"] == cid for r in results):
                    ordered_results.append(
                        next(r for r in results if r["crop_id"] == cid)
                    )
            payload = {"results": ordered_results, "crops": views}
            if qids:
                payload["question"] = self.question_payload(
                    next(iter(qids))
                )
            return payload

    def mark_pending(self, crop_id):
        with self.lock:
            row = self.by_crop.get(crop_id)
            if row is None:
                raise KeyError(crop_id)
            row["answer_kind"] = ""
            row["label_status"] = "pending"
            row["blank"] = ""
            row["verdict"] = ""
            self.labels.pop(crop_id, None)
            self._write_csvs()
            return self.crop_view(row)


class Handler(BaseHTTPRequestHandler):
    store = None  # set by main()
    crops_root = None  # Path
    index_html = INDEX_HTML
    server_version = "CornMarkLabeler/1.0"

    def log_message(self, fmt, *args):  # quieter logs
        sys.stderr.write(f"{self.address_string()} - {fmt % args}\n")

    # ---- helpers ------------------------------------------------------

    def _json(self, obj, code=200):
        body = json.dumps(obj).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _html(self, html):
        body = html.encode()
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _read_body(self):
        n = int(self.headers.get("Content-Length") or 0)
        return json.loads(self.rfile.read(n) or b"{}")

    # ---- routes -------------------------------------------------------

    def do_GET(self):
        u = urlparse(self.path)
        if u.path == "/":
            return self._html(self.index_html)
        if u.path == "/api/questions":
            return self._json(self.store.questions_summary())
        if u.path.startswith("/api/question/"):
            qid = u.path.rsplit("/", 1)[-1]
            payload = self.store.question_payload(qid)
            if not payload["crops"]:
                return self._json({"error": "unknown question"}, 404)
            return self._json(payload)
        if u.path == "/img":
            return self._img(parse_qs(u.query))
        return self._json({"error": "not found"}, 404)

    def do_POST(self):
        u = urlparse(self.path)
        try:
            body = self._read_body()
        except (json.JSONDecodeError, UnicodeDecodeError, ValueError):
            return self._json({"error": "bad json"}, 400)
        if u.path == "/api/label":
            crop_id = body.get("crop_id", "")
            try:
                view = self.store.save_label(crop_id, body)
            except KeyError:
                return self._json({"error": "unknown crop_id"}, 404)
            except ValueError as e:
                return self._json({"error": str(e)}, 400)
            # fresh class list for the question
            qid = self.store.by_crop[crop_id]["question_id"]
            payload = self.store.question_payload(qid)
            return self._json(
                {
                    "crop": view,
                    "classes": payload["classes"],
                    "next_class": payload["next_class"],
                }
            )
        if u.path == "/api/label-bulk":
            crop_ids = body.get("crop_ids")
            if not isinstance(crop_ids, list) or not crop_ids:
                return self._json(
                    {"error": "crop_ids must be a non-empty list"}, 400
                )
            if not all(isinstance(c, str) for c in crop_ids):
                return self._json(
                    {"error": "crop_ids must be strings"}, 400
                )
            try:
                return self._json(self.store.save_labels_bulk(crop_ids, body))
            except ValueError as e:
                return self._json({"error": str(e)}, 400)
        if u.path == "/api/pending":
            crop_id = body.get("crop_id", "")
            try:
                view = self.store.mark_pending(crop_id)
            except KeyError:
                return self._json({"error": "unknown crop_id"}, 404)
            return self._json({"crop": view})
        return self._json({"error": "not found"}, 404)

    def _img(self, qs):
        rel = (qs.get("path") or [""])[0]
        # sanitize: relative path inside crops root, png only
        rel_path = Path(rel)
        if rel_path.is_absolute() or ".." in rel_path.parts:
            return self._json({"error": "bad path"}, 400)
        target = (self.crops_root / rel_path).resolve()
        root = self.crops_root.resolve()
        if (
            root not in target.parents
            or target.suffix != ".png"
            or not target.is_file()
        ):
            return self._json({"error": "not found"}, 404)
        data = target.read_bytes()
        self.send_response(200)
        self.send_header("Content-Type", "image/png")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(data)


def main():
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument(
        "--dataset",
        default=None,
        help="dataset dir containing the manifest/labels/splits "
        "CSVs (default: benchmarks/answer-grouping/datasets/"
        "v2025-11-unlabeled under the repo root)",
    )
    ap.add_argument(
        "--crops-root",
        default=None,
        help="root that crop_path values are relative to "
        "(default: benchmarks/answer-grouping/out)",
    )
    ap.add_argument("--port", type=int, default=8777)
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument(
        "--labeler", default="", help="default labeler id prefilled in the UI"
    )
    args = ap.parse_args()

    repo = Path(__file__).resolve().parents[2]
    dataset = (
        Path(args.dataset)
        if args.dataset
        else repo / "benchmarks/answer-grouping/datasets/v2025-11-unlabeled"
    )
    crops_root = (
        Path(args.crops_root)
        if args.crops_root
        else repo / "benchmarks/answer-grouping/out"
    )

    if not (dataset / MANIFEST_NAME).is_file():
        sys.exit(f"manifest not found: {dataset / MANIFEST_NAME}")
    if not crops_root.is_dir():
        sys.exit(
            f"crops root not found: {crops_root} "
            "(regenerate per benchmarks/answer-grouping/README.md)"
        )

    store = LabelStore(dataset)
    Handler.store = store
    Handler.crops_root = crops_root.resolve()

    # surface default labeler to the page via a tiny shim
    html = INDEX_HTML.replace(
        "localStorage.getItem('ag_labeler') || ''",
        "localStorage.getItem('ag_labeler') || " + json.dumps(args.labeler),
    )
    Handler.index_html = html  # prefill --labeler into the page

    server = ThreadingHTTPServer((args.host, args.port), Handler)
    n_pending = sum(
        1
        for r in store.manifest
        if (r["label_status"] or "pending") == "pending"
        and r["crop_id"] not in store.labels
    )
    print(f"dataset : {dataset}")
    print(f"crops   : {crops_root}")
    print(f"pending : {n_pending} / {len(store.manifest)}")
    print(f"labeler : {args.labeler or '(set in UI)'}")
    print(f"open    : http://{args.host}:{args.port}/")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
