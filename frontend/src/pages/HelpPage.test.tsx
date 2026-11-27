import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router";
import { afterEach, describe, expect, it, vi } from "vitest";

import { HelpPage } from "./HelpPage";

const ME = {
  id: "1",
  email: "u@example.com",
  first_name: "",
  last_name: "",
  is_superuser: false,
  is_learner: false,
};

function stubMe(body: unknown, status = 200) {
  vi.stubGlobal(
    "fetch",
    vi.fn(async () =>
      new Response(JSON.stringify(body), {
        status,
        headers: { "Content-Type": "application/json" },
      }),
    ),
  );
}

function renderPage() {
  return render(
    <MemoryRouter initialEntries={["/help"]}>
      <HelpPage />
    </MemoryRouter>,
  );
}

afterEach(() => {
  vi.unstubAllGlobals();
});

describe("HelpPage", () => {
  it("lists articles for anonymous visitors", async () => {
    stubMe({ code: "unauthenticated", detail: "no", request_id: "" }, 401);
    renderPage();
    expect(await screen.findByText("Welcome to CornMark")).toBeInTheDocument();
    expect(
      screen.getByRole("link", { name: /Welcome to CornMark/ }),
    ).toHaveAttribute("href", "/help/welcome");
    // Staff-only articles are visible to anonymous visitors.
    expect(screen.getByText("The exam grading workflow")).toBeInTheDocument();
  });

  it("filters articles by search query", async () => {
    stubMe({ code: "unauthenticated", detail: "no", request_id: "" }, 401);
    const user = userEvent.setup();
    renderPage();
    await screen.findByText("Welcome to CornMark");

    await user.type(screen.getByLabelText("Search help articles"), "hidden tests");
    expect(screen.getByText("Code projects for staff")).toBeInTheDocument();
    expect(screen.queryByText("Welcome to CornMark")).not.toBeInTheDocument();
  });

  it("shows an empty state when nothing matches", async () => {
    stubMe({ code: "unauthenticated", detail: "no", request_id: "" }, 401);
    const user = userEvent.setup();
    renderPage();
    await screen.findByText("Welcome to CornMark");

    await user.type(screen.getByLabelText("Search help articles"), "zzzznope");
    expect(screen.getByText(/No articles match/)).toBeInTheDocument();
  });

  it("hides staff articles from learner accounts", async () => {
    stubMe({ ...ME, is_learner: true });
    renderPage();
    expect(await screen.findByText("Code projects for students")).toBeInTheDocument();
    expect(screen.queryByText("The exam grading workflow")).not.toBeInTheDocument();
    expect(screen.queryByText("Code projects for staff")).not.toBeInTheDocument();
    expect(screen.getByText("Welcome to CornMark")).toBeInTheDocument();
  });
});
