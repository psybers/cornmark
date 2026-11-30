% CornMark Prolog driver (ADR 0091).
%
% Control plane for prolog_harness.py inside the sandbox. Invoked as::
%
%   swipl -q -s prolog_driver.pl -g cm_run -t halt
%
% reads one JSON object from stdin describing the job, loads the
% student's .pl sources, performs the requested check, and prints
% exactly one result line on stdout:
%
%   __CORNMARK_RESULT__ <nonce> <json>
%
% <json> is {"ok":true,"result":{"t":"str","v":"<term text>"}} for
% function calls, {"ok":true,"cases":[{"name":..,"status":..},...]}
% for unit tests, or
% {"ok":false,"error":{"type":"...","message":"..."}} on failure.
%
% Every predicate is ``cm_``-prefixed and there is no ``main/1``: the
% driver shares the ``user`` module with student sources, so a
% student-defined ``main/1`` (the CLI convention) or ``run/0`` must
% never collide with driver internals.
%
% Result-marker integrity: student code runs in this same process, so
% nothing the driver keeps as ordinary Prolog data is secret from it.
% The nonce is therefore stored only in ``nb_setval/2`` cells keyed by
% atoms derived from the nonce itself — ``nb_setval`` keys are not
% enumerable and the key derivation needs the nonce, which student
% code cannot recover, so a forged nonce-tagged marker is impossible.
% The payload is stored the same way and printed by an ``at_halt/1``
% hook registered before any student source loads. SWI-Prolog runs
% at_halt goals in reverse registration order for goals registered
% during normal execution, while hooks a student file registers via
% ``:- at_halt/1`` directives run after this one — either way every
% student-printed ``__CORNMARK_RESULT__`` line lacks the nonce and is
% ignored by the harness, which accepts only the last line carrying
% ``__CORNMARK_RESULT__ <nonce> ``. A student hook that calls
% ``halt``/``abort`` suppresses this hook entirely: no marker is
% emitted and the harness maps that onto a fail-closed Crash/Exit.
% A run that never completes stores no payload, so the hook emits an
% ``aborted`` error rather than a student-influenced result.
%
% Modes:
%   function: {"mode":"function","files":["<abs .pl path>",...],
%              "pred":"name/arity","args":["<term text>",...],
%              "nonce":"..."}
%   unit:     {"mode":"unit","files":[...],"test_file":"<abs path>",
%              "timeout":<seconds>,"nonce":"..."}

:- use_module(library(http/json)).
:- use_module(library(plunit)).


% ---------------------------------------------------------------------------
% entry point (called via -g cm_run)
% ---------------------------------------------------------------------------

cm_run :-
    % A boot failure (unreadable spec, missing nonce, ...) must not
    % emit a marker at all: the harness maps "no marker" plus the exit
    % status onto Crash/Exit failures, which fail closed.
    catch(cm_boot, _, true).

cm_boot :-
    json_read_dict(user_input, Spec),
    is_dict(Spec),
    cm_spec_get(Spec, nonce, Nonce),
    atomic_list_concat(['cmn_', Nonce], Kn),
    atomic_list_concat(['cmr_', Nonce], Kr),
    nb_setval(Kn, Nonce),
    % Register the emitter before any student source loads; see the
    % header comment for the exact at_halt ordering guarantees.
    at_halt(cm_emit_final(Kn, Kr)),
    Ctx = _{nonce: Nonce, key: Kr},
    Mode = Spec.get(mode, ""),
    (   Mode == "function"
    ->  cm_run_function(Ctx, Spec)
    ;   Mode == "unit"
    ->  cm_run_unit(Ctx, Spec)
    ;   cm_store_error(Ctx, bad_spec, "unknown mode")
    ).


% ---------------------------------------------------------------------------
% result storage and final emission
% ---------------------------------------------------------------------------

% All result paths store the payload under the derived key; nothing is
% printed until the at_halt hook runs after every student hook.
cm_store(Ctx, Dict0) :-
    nb_setval(Ctx.key, result(Ctx.nonce, Dict0)).

cm_emit_ok(Ctx, Term) :-
    cm_store(Ctx, _{ok: true, result: _{t: "str", v: Term}}).

cm_emit_cases(Ctx, Cases) :-
    cm_store(Ctx, _{ok: true, cases: Cases}).

cm_emit_error(Ctx, Type, Message) :-
    cm_store(Ctx, _{ok: false, error: _{type: Type, message: Message}}).

cm_store_error(Ctx, Type, Message) :-
    cm_emit_error(Ctx, Type, Message).

cm_emit_internal(Ctx, E) :-
    term_string(E, S, []),
    cm_emit_error(Ctx, internal, S).

cm_emit_final(Kn, Kr) :-
    (   nb_getval(Kr, result(Nonce, Dict0))
    ->  cm_print_result(Nonce, Dict0)
    ;   nb_getval(Kn, Nonce)
    ->  cm_print_result(Nonce,
                        _{ok: false,
                          error: _{type: aborted,
                                    message: "run did not complete"}})
    ;   true
    ).

cm_print_result(Nonce, Dict0) :-
    Dict = Dict0.put(nonce, Nonce),
    % width(0): the marker protocol is one line per result.
    with_output_to(string(S), json_write_dict(current_output, Dict, [width(0)])),
    format('~w ~w ~w~n', ['__CORNMARK_RESULT__', Nonce, S]),
    flush_output.


% ---------------------------------------------------------------------------
% shared helpers
% ---------------------------------------------------------------------------

cm_spec_get(Spec, Key, Value) :-
    (   get_dict(Key, Spec, Value)
    ->  true
    ;   throw(error(missing_field(Key), _))
    ).

% load_files reports syntax/compile errors via print_message and can
% still succeed with a partially loaded file, so consult the errors
% statistic delta around each load: any error-kind message means the
% file did not load cleanly and must be reported as load_error rather
% than silently executing a truncated program.
cm_load_sources(Files) :-
    forall(member(F, Files), cm_load_one(F)).

cm_load_one(F) :-
    statistics(errors, E0),
    catch(load_files(F, [silent(true)]),
          E,
          throw(error(load_failed(F, E), _))),
    statistics(errors, E1),
    (   E1 > E0
    ->  throw(error(load_failed(F, load_errors), _))
    ;   true
    ).

cm_load_failed_message(F, load_errors, M) :- !,
    format(string(M), "failed to load ~w: syntax or compile errors", [F]).
cm_load_failed_message(F, E, M) :-
    term_string(E, ES, []),
    format(string(M), "failed to load ~w: ~w", [F, ES]).

% ``name/arity`` is parsed as a Prolog term so quoted atom names
% (``'my pred'/3``) resolve to their real names; ``a/b/2`` and other
% malformed shapes fail the '/'(Name, Arity) shape check.
cm_parse_pred(NameArity, Name, Arity) :-
    catch(term_string(Term, NameArity, [module(user), quoted(true)]),
          _,
          throw(error(bad_predicate, _))),
    (   Term =.. ['/', N, A],
        atom(N),
        integer(A),
        A >= 0
    ->  Name = N,
        Arity = A
    ;   throw(error(bad_predicate, _))
    ).

% term_string/3 parses a full term and rejects trailing garbage.
cm_parse_arg_text(Text, Term) :-
    catch(term_string(Term, Text, [module(user)]),
          E,
          throw(error(bad_argument(E), _))).

cm_term_to_text(Term, Text) :-
    catch(term_string(Term, Text, [quoted(true)]),
          E,
          throw(error(bad_result(E), _))).


% ---------------------------------------------------------------------------
% function mode
% ---------------------------------------------------------------------------

cm_run_function(Ctx, Spec) :-
    cm_spec_get(Spec, files, Files),
    cm_spec_get(Spec, pred, PredSpec),
    cm_spec_get(Spec, args, ArgTexts),
    catch(cm_function_body(Ctx, Files, PredSpec, ArgTexts),
          E,
          cm_emit_function_error(Ctx, E)).

cm_emit_function_error(Ctx, error(load_failed(F, E), _)) :- !,
    cm_load_failed_message(F, E, M),
    cm_emit_error(Ctx, load_error, M).
cm_emit_function_error(Ctx, error(bad_predicate, _)) :- !,
    cm_emit_error(Ctx, arity_mismatch, "invalid target_function 'name/arity'").
cm_emit_function_error(Ctx, error(bad_argument(E), _)) :- !,
    term_string(E, S, []),
    cm_emit_error(Ctx, bad_literal, S).
cm_emit_function_error(Ctx, error(bad_result(_), _)) :- !,
    cm_emit_error(Ctx, bad_result, "result term could not be serialized").
cm_emit_function_error(Ctx, error(unbound_result, _)) :- !,
    cm_emit_error(Ctx, unbound_result,
                  "predicate succeeded without binding its output argument").
cm_emit_function_error(Ctx, error(missing_function(_), _)) :- !,
    cm_emit_error(Ctx, missing_function, "target predicate is not defined").
cm_emit_function_error(Ctx, error(arity_mismatch(_), _)) :- !,
    cm_emit_error(Ctx, arity_mismatch, "case arity does not match target_function").
cm_emit_function_error(Ctx, error(call_failed(E), _)) :- !,
    term_string(E, S, []),
    cm_emit_error(Ctx, prolog_error, S).
cm_emit_function_error(Ctx, error(missing_field(K), _)) :- !,
    format(string(M), "missing spec field ~w", [K]),
    cm_emit_error(Ctx, bad_spec, M).
% halt/abort raise unwind/1 terms that bypass the per-call catch and
% land here; that is student behaviour, not an infra fault.
cm_emit_function_error(Ctx, unwind(_)) :- !,
    cm_emit_error(Ctx, aborted, "student code terminated the run early (halt/abort)").
cm_emit_function_error(Ctx, _) :-
    cm_emit_internal(Ctx, unexpected_error).

cm_function_body(Ctx, Files, PredSpec, ArgTexts) :-
    cm_load_sources(Files),
    cm_parse_pred(PredSpec, Name, Arity),
    (   current_predicate(user:Name/Arity)
    ->  true
    ;   throw(error(missing_function(Name/Arity), _))
    ),
    length(ArgTexts, NArgs),
    (   NArgs =:= Arity
    ->  Mode = value
    ;   Arity =:= NArgs + 1
    ->  Mode = output
    ;   throw(error(arity_mismatch(NArgs/Arity), _))
    ),
    maplist(cm_parse_arg_text, ArgTexts, ArgTerms),
    (   Mode == value
    ->  Goal =.. [Name|ArgTerms],
        (   catch(call(Goal), E, throw(error(call_failed(E), _)))
        ->  Result = true
        ;   Result = false
        )
    ;   append(ArgTerms, [OutVar], CallArgs),
        Goal =.. [Name|CallArgs],
        (   catch(call(Goal), E, throw(error(call_failed(E), _)))
        ->  (   var(OutVar)
            ->  throw(error(unbound_result, _))
            ;   Result = OutVar
            )
        ;   Result = false
        )
    ),
    cm_term_to_text(Result, Text),
    cm_emit_ok(Ctx, Text).


% ---------------------------------------------------------------------------
% unit (plunit) mode
% ---------------------------------------------------------------------------

cm_run_unit(Ctx, Spec) :-
    cm_spec_get(Spec, files, Files),
    cm_spec_get(Spec, test_file, TestFile),
    cm_spec_get(Spec, timeout, Timeout),
    catch(cm_unit_body(Ctx, Files, TestFile, Timeout),
          E,
          cm_emit_unit_error(Ctx, E)).

cm_emit_unit_error(Ctx, error(load_failed(F, E), _)) :- !,
    cm_load_failed_message(F, E, M),
    cm_emit_error(Ctx, load_error, M).
cm_emit_unit_error(Ctx, error(missing_field(K), _)) :- !,
    format(string(M), "missing spec field ~w", [K]),
    cm_emit_error(Ctx, bad_spec, M).
cm_emit_unit_error(Ctx, unwind(_)) :- !,
    cm_emit_error(Ctx, aborted, "student code terminated the run early (halt/abort)").
cm_emit_unit_error(Ctx, _) :-
    cm_emit_internal(Ctx, unexpected_error).

cm_unit_body(Ctx, Files, TestFile, Timeout) :-
    % The harness lists the test file in ``files`` AND as ``test_file``;
    % load every path exactly once, test file last.
    (   memberchk(TestFile, Files)
    ->  All = Files
    ;   append(Files, [TestFile], All)
    ),
    cm_load_sources(All),
    findall(Unit-Name,
            current_test(Unit, Name, _, _, _),
            Pairs0),
    sort(Pairs0, Pairs),
    maplist(cm_run_one_test(Timeout), Pairs, Cases),
    cm_emit_cases(Ctx, Cases).

cm_run_one_test(Timeout, Unit-Name, _{name: NameText, status: Status}) :-
    format(string(NameText), '~w:~w', [Unit, Name]),
    catch(cm_one_test_body(Unit, Name, Timeout, Status0),
          _,
          Status0 = error),
    Status = Status0.

cm_one_test_body(Unit, Name, Timeout, Status) :-
    (   catch(run_tests(Unit:Name, [summary(S), timeout(Timeout)]),
              _,
              fail)
    ->  (   S.passed > 0
        ->  Status = passed
        ;   S.failed > 0
        ->  Status = failed
        ;   S.timeout > 0
        ->  Status = failed
        ;   Status = skipped
        )
    ;   Status = error
    ).
