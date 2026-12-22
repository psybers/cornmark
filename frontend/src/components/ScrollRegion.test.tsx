import { render, screen, act } from "@testing-library/react";
import { beforeEach, afterEach, describe, expect, it, vi } from "vitest";

import { ScrollRegion } from "./ScrollRegion";

type ROCallback = (entries: unknown[], observer: unknown) => void;

let roCallbacks: ROCallback[] = [];

class MockResizeObserver {
  cb: ROCallback;
  constructor(cb: ROCallback) {
    this.cb = cb;
    roCallbacks.push(cb);
  }
  observe() {}
  unobserve() {}
  disconnect() {}
}

function setOverflow(el: HTMLElement, overflowing: boolean) {
  Object.defineProperty(el, "scrollWidth", {
    value: overflowing ? 500 : 100,
    configurable: true,
  });
  Object.defineProperty(el, "clientWidth", { value: 100, configurable: true });
  Object.defineProperty(el, "scrollHeight", {
    value: overflowing ? 500 : 100,
    configurable: true,
  });
  Object.defineProperty(el, "clientHeight", {
    value: 100,
    configurable: true,
  });
}

describe("ScrollRegion", () => {
  const OriginalRO = globalThis.ResizeObserver;

  beforeEach(() => {
    roCallbacks = [];
    vi.stubGlobal("ResizeObserver", MockResizeObserver);
  });

  afterEach(() => {
    vi.stubGlobal("ResizeObserver", OriginalRO);
    vi.unstubAllGlobals();
  });

  it("exposes an accessible name and region role", () => {
    render(
      <ScrollRegion label="Quiz list table" className="overflow-x-auto">
        <table />
      </ScrollRegion>,
    );
    expect(
      screen.getByRole("region", { name: "Quiz list table" }),
    ).toBeInTheDocument();
  });

  it("is not in the tab order when content fits without scrolling", () => {
    render(
      <ScrollRegion label="Fitting content" className="overflow-x-auto">
        <table />
      </ScrollRegion>,
    );
    const region = screen.getByRole("region", { name: "Fitting content" });
    // jsdom reports zero dimensions, which the hook treats as non-overflowing.
    expect(region).not.toHaveAttribute("tabindex");
  });

  it("becomes keyboard-focusable when content overflows", () => {
    render(
      <ScrollRegion label="Wide table" className="overflow-x-auto">
        <table />
      </ScrollRegion>,
    );
    const region = screen.getByRole("region", { name: "Wide table" });
    setOverflow(region, true);
    act(() => {
      roCallbacks.forEach((cb) => cb([], null));
    });
    expect(region).toHaveAttribute("tabindex", "0");
  });

  it("leaves the tab order again when overflow is resolved", () => {
    render(
      <ScrollRegion label="Resizing table" className="overflow-x-auto">
        <table />
      </ScrollRegion>,
    );
    const region = screen.getByRole("region", { name: "Resizing table" });
    setOverflow(region, true);
    act(() => {
      roCallbacks.forEach((cb) => cb([], null));
    });
    expect(region).toHaveAttribute("tabindex", "0");
    setOverflow(region, false);
    act(() => {
      roCallbacks.forEach((cb) => cb([], null));
    });
    expect(region).not.toHaveAttribute("tabindex");
  });

  it("passes through className so clipping styles are preserved", () => {
    render(
      <ScrollRegion label="Styled" className="overflow-x-auto rounded-lg">
        <table />
      </ScrollRegion>,
    );
    expect(screen.getByRole("region", { name: "Styled" })).toHaveClass(
      "overflow-x-auto",
    );
  });
});
