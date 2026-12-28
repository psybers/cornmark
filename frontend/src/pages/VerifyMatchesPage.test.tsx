import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import {
  createMemoryRouter,
  createRoutesFromElements,
  RouterProvider,
} from "react-router";
import { describe, expect, it, vi } from "vitest";

import { appRoutes } from "../App";
import type { ExamPacketMatch } from "../api/client";

// react-pdf/pdf.js cannot run in jsdom; mock Document/Page so the
// viewer dialog renders deterministically.
vi.mock("react-pdf", async () => {
  const React = await import("react");
  return {
    pdfjs: { GlobalWorkerOptions: { workerSrc: "" } },
    Document: ({
      children,
      onLoadSuccess,
    }: {
      children: React.ReactNode;
      onLoadSuccess?: (doc: { numPages: number }) => void;
    }) => {
      React.useEffect(() => {
        onLoadSuccess?.({ numPages: 3 });
      }, [onLoadSuccess]);
      return <div data-testid="pdf-document">{children}</div>;
    },
    Page: ({ pageNumber }: { pageNumber: number }) => (
      <div data-testid="pdf-page">page {pageNumber}</div>
    ),
  };
});

function jsonResponse(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

const COURSE = {
  id: "c1",
  name: "Bio 101",
  role: "instructor",
  has_lms: false,
  last_sync_at: null,
  last_sync_error: "",
  last_roster_sync_at: null,
  sync_stale: false,
};

const PACKET: ExamPacketMatch = {
  id: 11,
  batch_id: 1,
  version_label: null,
  packet_index: 0,
  page_map: [0, 1, 2],
  page_order_version: 1,
  status: "candidate",
  enrollment_id: null,
  student_name: null,
  suggested_enrollment_id: null,
  suggested_student_name: null,
  suggested_login_id: null,
  suggested_sis_user_id: null,
  suggested_provider_user_id: null,
  suggested_section: null,
  suggested_manually_added: null,
  suggested_enrollment_state: null,
  suggestion: {},
  suggestion_stale: false,
  match_history: [],
  confirmed_at: null,
  match_version: 1,
  created_at: "2026-01-01T00:00:00Z",
};

const VERIFICATION = {
  total: 1,
  candidate: 1,
  confirmed: 0,
  all_candidates_resolved: false,
  complete: false,
};

function stubApi(
  opts: {
    deferCrops?: boolean;
    courseRole?: string;
    crops?: unknown[];
    packets?: (typeof PACKET)[];
    pageSize?: number;
    totalCount?: number;
    onBulkMatch?: (body: unknown) => void;
    bulkResponse?: unknown;
    onPacketRequest?: (url: string) => Promise<void>;
    onConfirm?: (body: unknown, packetId: string) => void;
    rosterResults?: unknown[];
  } = {},
) {
  vi.stubGlobal(
    "fetch",
    vi.fn((input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input);
      if (url === "/api/v1/auth/csrf/") {
        return Promise.resolve(jsonResponse({ csrf_token: "test-csrf" }));
      }
      if (url === "/api/v1/auth/me/") {
        return Promise.resolve(
          jsonResponse(
            { detail: "unauthenticated", code: "unauthenticated", request_id: "t" },
            401,
          ),
        );
      }
      if (url === "/api/v1/courses/c1/") {
        return Promise.resolve(
          jsonResponse({ ...COURSE, role: opts.courseRole ?? "instructor" }),
        );
      }
      if (url === "/api/v1/courses/c1/assignments/7/") {
        return Promise.resolve(jsonResponse({ id: "7" }));
      }
      if (url.includes("/roster/")) {
        return Promise.resolve(
          jsonResponse({
            count: opts.rosterResults?.length ?? 0,
            next: null,
            previous: null,
            results: opts.rosterResults ?? [],
          }),
        );
      }
      if (url.includes("/exam-verification/")) {
        return Promise.resolve(jsonResponse(VERIFICATION));
      }
      if (url.includes("/exam-batches/")) {
        return Promise.resolve(
          jsonResponse({
            results: [
              {
                id: 1,
                packet_count: 1,
                job_id: null,
                version: 1,
                version_label: "A",
                version_hold: false,
                version_detection: {},
                original_filename: "scan-week3.pdf",
                page_count: 3,
                status: "completed",
                error: "",
                created_at: "2026-01-01T00:00:00Z",
              },
            ],
            max_file_bytes: 1000000,
            max_file_pages: 100,
          }),
        );
      }
      if (url.includes("/exam-match-bulk/")) {
        const body = JSON.parse(String(init?.body ?? "{}")) as {
          items?: { packet_id: number }[];
        };
        opts.onBulkMatch?.(body);
        const items = body.items ?? [];
        return Promise.resolve(
          jsonResponse(
            opts.bulkResponse ?? {
              results: items.map((item) => ({ packet_id: item.packet_id, ok: true })),
              applied: items.length,
              failed: 0,
            },
          ),
        );
      }
      if (url.includes("/crops/")) {
        if (opts.deferCrops) {
          return new Promise<Response>(() => {});
        }
        return Promise.resolve(jsonResponse({ crops: opts.crops ?? [] }));
      }
      const confirmMatch = url.match(/\/exam-packets\/(\d+)\/confirm\//);
      if (confirmMatch) {
        const body = JSON.parse(String(init?.body ?? "{}")) as unknown;
        opts.onConfirm?.(body, confirmMatch[1]);
        return Promise.resolve(
          jsonResponse({
            ...(opts.packets?.find((p) => String(p.id) === confirmMatch[1]) ?? PACKET),
            status: "confirmed",
          }),
        );
      }
      if (url.includes("/exam-packets/")) {
        const all = opts.packets ?? [PACKET];
        const respond = () => {
          const params = new URL(url, "https://cornmark.test").searchParams;
          const batch = params.get("batch");
          const packetNumber = params.get("packet_number");
          const filtered = all.filter(
            (packet) =>
              (!batch || packet.batch_id === Number(batch)) &&
              (!packetNumber || packet.packet_index + 1 === Number(packetNumber)),
          );
          const pageSize = opts.pageSize ?? filtered.length;
          const page = Number(params.get("page") ?? "1");
          const start = (page - 1) * pageSize;
          const results = filtered.slice(start, start + pageSize);
          return jsonResponse({
            count: opts.totalCount ?? filtered.length,
            next: start + pageSize < filtered.length ? "next" : null,
            previous: page > 1 ? "previous" : null,
            results,
          });
        };
        return (opts.onPacketRequest?.(url) ?? Promise.resolve()).then(respond);
      }
      return Promise.resolve(
        jsonResponse(
          { detail: "not found", code: "not_found", request_id: "t" },
          404,
        ),
      );
    }),
  );
}

function renderApp(initialEntry = "/courses/c1/exams/7/verify-matches") {
  const router = createMemoryRouter(createRoutesFromElements(appRoutes), {
    initialEntries: [initialEntry],
  });
  return render(<RouterProvider router={router} />);
}

describe("VerifyMatchesPage grading link", () => {
  it("renders identity-crop loading as compact non-live block copy", async () => {
    stubApi({ deferCrops: true });
    renderApp();

    const loading = await screen.findByText("Loading identity crops…");
    expect(loading.tagName).toBe("P");
    expect(loading).not.toHaveAttribute("role");
    expect(loading).toHaveClass("text-xs");
    expect(loading).not.toHaveClass("text-sm");
  });

  it("labels identity crops from their visible captions (A11Y-15)", async () => {
    stubApi({
      crops: [{ kind: "name", page: 0, image: "AAAA" }],
    });
    renderApp();

    // One programmatic source: the visible caption labels the image.
    expect(await screen.findByText("name crop, page 1")).toBeInTheDocument();
    expect(
      screen.getByRole("img", { name: "name crop, page 1" }),
    ).toBeInTheDocument();
  });

  it("hides the Grading link when no packets are confirmed", async () => {
    stubApi();
    renderApp();

    await screen.findByRole("button", { name: "Show packet pages" });
    expect(
      screen.getByRole("link", { name: /Help: verifying packet matches/ }),
    ).toHaveAttribute("href", "/help/scan-batches-matching#verifying-matches");
    expect(
      screen.queryByRole("link", { name: "Grading →" }),
    ).not.toBeInTheDocument();
    expect(
      screen.getByRole("link", {
        name: "Full packet PDF opens in a new tab",
      }),
    ).toHaveAttribute("target", "_blank");
  });
});

describe("VerifyMatchesPage shareable batch and packet filters", () => {
  const filterPackets = [
    PACKET,
    { ...PACKET, id: 12, batch_id: 1, packet_index: 1 },
    { ...PACKET, id: 13, batch_id: 2, packet_index: 2 },
  ];

  it("honors a batch and packet-number deep link using one-based packet labels", async () => {
    stubApi({ packets: filterPackets });
    renderApp("/courses/c1/exams/7/verify-matches?batch=1&packet_number=2");

    expect(
      await screen.findByRole("heading", { name: /Packet 2/ }),
    ).toBeInTheDocument();
    expect(screen.queryByRole("heading", { name: /Packet 1/ })).not.toBeInTheDocument();
    expect(screen.queryByRole("heading", { name: /Packet 3/ })).not.toBeInTheDocument();
    expect(screen.getByLabelText("Batch")).toHaveValue("1");
    expect(screen.getByLabelText("Packet number")).toHaveValue(2);
    expect(screen.getByText(/Filters and the current page are encoded in this page's URL/)).toBeInTheDocument();
    expect(screen.getByText(/not upload-order positions/)).toBeInTheDocument();
  });

  it("ignores a stale unfiltered response after the batch filter changes", async () => {
    let releaseInitial!: () => void;
    const initialGate = new Promise<void>((resolve) => {
      releaseInitial = resolve;
    });
    let initialRequestSeen = false;
    stubApi({
      packets: filterPackets,
      onPacketRequest: (url) => {
        const hasBatch = new URL(url, "https://cornmark.test").searchParams.has("batch");
        if (!hasBatch && !initialRequestSeen) {
          initialRequestSeen = true;
          return initialGate;
        }
        return Promise.resolve();
      },
    });
    const user = userEvent.setup();
    renderApp();

    const batchSelect = await screen.findByLabelText("Batch");
    await screen.findByRole("option", { name: /Batch 1/ });
    await user.selectOptions(batchSelect, "1");
    expect(await screen.findByRole("heading", { name: /Packet 1/ })).toBeInTheDocument();

    releaseInitial();
    await waitFor(() => {
      expect(screen.queryByRole("heading", { name: /Packet 3/ })).not.toBeInTheDocument();
    });
    expect(screen.getByRole("heading", { name: /Packet 1/ })).toBeInTheDocument();
  });

  it("keeps fast multi-character student search input responsive while the URL catches up", async () => {
    stubApi({ packets: filterPackets });
    const user = userEvent.setup();
    renderApp();

    const search = await screen.findByLabelText("Search confirmed student");
    search.focus();
    await user.keyboard("Alice");

    expect(search).toHaveValue("Alice");
    expect(search).toHaveFocus();
  });

  it("applies visible batch and packet-jump controls, including Enter-key packet submission", async () => {
    stubApi({ packets: filterPackets });
    const user = userEvent.setup();
    renderApp();

    expect(await screen.findByRole("heading", { name: /Packet 3/ })).toBeInTheDocument();
    await user.selectOptions(screen.getByLabelText("Batch"), "1");
    await waitFor(() => {
      expect(screen.queryByRole("heading", { name: /Packet 3/ })).not.toBeInTheDocument();
    });

    const packetInput = screen.getByLabelText("Packet number");
    packetInput.focus();
    expect(packetInput).toHaveFocus();
    await user.keyboard("2{Enter}");

    expect(await screen.findByRole("heading", { name: /Packet 2/ })).toBeInTheDocument();
    expect(screen.queryByRole("heading", { name: /Packet 1/ })).not.toBeInTheDocument();
    expect(packetInput).toHaveFocus();
  });
});

describe("VerifyMatchesPage suggested-match evidence", () => {
  const suggestedPacket: ExamPacketMatch = {
    ...PACKET,
    suggestion: { status: "suggested", basis: "id" },
    suggested_enrollment_id: 101,
    suggested_student_name: "Alex Doe",
    suggested_login_id: "alex.doe@example.com",
    suggested_sis_user_id: "00000001",
    suggested_provider_user_id: "u-alex",
    suggested_section: "Section A",
    suggested_manually_added: false,
    suggested_enrollment_state: "active",
  };

  it("shows roster identifiers and match basis beside a direct confirmation action", async () => {
    let confirmBody: unknown;
    let confirmedPacketId: string | undefined;
    stubApi({
      packets: [suggestedPacket],
      onConfirm: (body, packetId) => {
        confirmBody = body;
        confirmedPacketId = packetId;
      },
    });
    const user = userEvent.setup();
    renderApp();

    expect(await screen.findByText("Suggested roster match:")).toBeInTheDocument();
    expect(screen.getByText("Alex Doe")).toBeInTheDocument();
    expect(
      screen.getByText(
        /login ID alex\.doe@example\.com · SIS ID 00000001 · provider ID u-alex · section Section A · provider · active/,
      ),
    ).toBeInTheDocument();
    expect(
      screen.getByText(/Match basis: institutional ID evidence\. OCR is advisory/),
    ).toBeInTheDocument();

    const action = screen.getByRole("button", {
      name: "Confirm suggested match for packet 1",
    });
    action.focus();
    expect(action).toHaveFocus();
    await user.keyboard("{Enter}");

    await waitFor(() => {
      expect(confirmBody).toEqual({
        enrollment_id: 101,
        expected_match_version: 1,
      });
    });
    expect(confirmedPacketId).toBe("11");
  });

  it("does not offer a direct action for the already-confirmed suggested enrollment", async () => {
    stubApi({
      packets: [
        {
          ...suggestedPacket,
          status: "confirmed",
          enrollment_id: 101,
          student_name: "Alex Doe",
        },
      ],
    });
    renderApp();

    expect(await screen.findByText("Matched to:")).toBeInTheDocument();
    expect(
      screen.queryByRole("button", { name: /suggested match for packet 1/ }),
    ).not.toBeInTheDocument();
  });

  it("disables the direct action with a visible reason when the suggested enrollment is inactive", async () => {
    stubApi({
      packets: [
        {
          ...suggestedPacket,
          suggested_enrollment_state: "inactive",
        },
      ],
    });
    renderApp();

    const action = await screen.findByRole("button", {
      name: "Confirm suggested match for packet 1",
    });
    expect(action).toBeDisabled();
    expect(
      screen.getByText("This enrollment is inactive; choose another active roster row."),
    ).toBeInTheDocument();
  });
});

describe("VerifyMatchesPage roster search evidence", () => {
  it("shows login, SIS, provider, section, origin, and state identifiers in results", async () => {
    let confirmBody: unknown;
    stubApi({
      rosterResults: [
        {
          id: "101",
          student_name: "Alex Doe",
          provider_user_id: "u-alex",
          sis_user_id: "00000001",
          login_id: "alex.doe@example.com",
          manually_added: false,
          section: "Section A",
          state: "active",
          needs_review: false,
          review_changes: [],
          last_synced_at: null,
        },
      ],
      onConfirm: (body) => {
        confirmBody = body;
      },
    });
    const user = userEvent.setup();
    renderApp();

    await user.type(await screen.findByLabelText("Search roster"), "alex");

    expect(await screen.findByText("Alex Doe")).toBeInTheDocument();
    expect(screen.getByText("Showing 1 roster result.")).toBeInTheDocument();
    expect(
      screen.getByText(
        /login ID alex\.doe@example\.com · SIS ID 00000001 · provider ID u-alex · section Section A · provider · active/,
      ),
    ).toBeInTheDocument();

    await user.click(screen.getByRole("button", { name: "Confirm" }));
    await waitFor(() => {
      expect(confirmBody).toEqual({
        enrollment_id: 101,
        expected_match_version: 1,
      });
    });
  });
});

describe("VerifyMatchesPage identity inspection", () => {
  it("uses larger zoomable crop figures that open a zoomed, highlighted source page", async () => {
    stubApi({
      crops: [
        {
          kind: "name",
          page: 1,
          rect: [0.1, 0.2, 0.3, 0.4],
          image: "AAAA",
        },
      ],
    });
    const user = userEvent.setup();
    renderApp();

    const image = await screen.findByRole("img", { name: "name crop, page 2" });
    expect(image.closest("figure")).toHaveClass("w-56");

    const open = screen.getByRole("button", {
      name: "View name crop on page 2 in PDF viewer for packet 1",
    });
    expect(open).toContainElement(image);
    expect(open).toHaveClass("cursor-zoom-in");
    expect(
      screen.queryByRole("button", { name: /Open page 2 in PDF viewer/ }),
    ).not.toBeInTheDocument();
    open.focus();
    expect(open).toHaveFocus();
    await user.keyboard("{Enter}");

    expect(
      await screen.findByRole("dialog", { name: "PDF viewer — Packet 1" }),
    ).toBeInTheDocument();
    expect(await screen.findByText("page 2")).toBeInTheDocument();
    expect(screen.getByText("200%")).toBeInTheDocument();
    expect(screen.getByTestId("pdf-highlight")).toHaveStyle({
      left: "10%",
      top: "20%",
      width: "30%",
      height: "40%",
    });

    await user.keyboard("{Escape}");
    await waitFor(() => {
      expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
    });
    expect(open).toHaveFocus();
  });

  it("renders every packet page thumbnail instead of truncating later pages", async () => {
    stubApi({
      packets: [
        {
          ...PACKET,
          page_map: [0, 1, 2, 3, 4],
        },
      ],
    });
    const user = userEvent.setup();
    renderApp();

    await user.click(
      await screen.findByRole("button", { name: "Show packet pages" }),
    );

    expect(
      screen.getByRole("button", { name: "View Packet 1 page 5 in PDF viewer" }),
    ).toBeInTheDocument();
    expect(screen.queryByText(/\+\d+ more/)).not.toBeInTheDocument();
  });
});

describe("VerifyMatchesPage staff permissions", () => {
  it("shows packet matching controls to a TA", async () => {
    stubApi({ courseRole: "ta" });
    const user = userEvent.setup();
    renderApp();

    expect(await screen.findByLabelText("Search roster")).toBeInTheDocument();
    await user.click(screen.getByRole("checkbox", { name: "Select packet 1 from batch 1" }));
    expect(
      (await screen.findAllByText(/1 selected across pages/)).length,
    ).toBeGreaterThan(0);
    expect(
      screen.getByRole("button", { name: "Confirm selected…" }),
    ).toBeInTheDocument();
  });

  it("shows the disabled bulk-confirm reason as persistent visible text", async () => {
    stubApi();
    const user = userEvent.setup();
    renderApp();

    expect(await screen.findByLabelText("Search roster")).toBeInTheDocument();
    await user.click(screen.getByRole("checkbox", { name: "Select packet 1 from batch 1" }));
    expect(
      (await screen.findAllByText(/1 selected across pages/)).length,
    ).toBeGreaterThan(0);
    // The fixture packet has no OCR suggestion, so the bulk-confirm action is
    // disabled and its reason must be readable without a `title` tooltip.
    const confirm = screen.getByRole("button", {
      name: /Confirm 0 suggestions/,
    });
    expect(confirm).toBeDisabled();
    expect(confirm).not.toHaveAttribute("title");
    expect(
      screen.getByText("No selected packet has an OCR suggestion to confirm."),
    ).toBeInTheDocument();
  });
});

describe("VerifyMatchesPage cross-page selection", () => {
  it("keeps the selection bar visible across pagination and supports review, removal, and clearing", async () => {
    const secondPacket = {
      ...PACKET,
      id: 12,
      batch_id: 2,
      packet_index: 1,
      match_version: 3,
    };
    stubApi({ packets: [PACKET, secondPacket], pageSize: 1, totalCount: 51 });
    const user = userEvent.setup();
    renderApp();

    await user.click(
      await screen.findByRole("button", { name: "Select visible packets" }),
    );
    expect(
      (await screen.findAllByText(/1 selected across pages/)).length,
    ).toBeGreaterThan(0);

    await user.click(screen.getByRole("button", { name: "Next →" }));
    expect(
      await screen.findByRole("checkbox", { name: "Select packet 2 from batch 2" }),
    ).toBeInTheDocument();
    expect(
      screen.getByRole("button", { name: "Confirm selected…" }),
    ).toBeInTheDocument();
    expect(screen.getAllByText(/0 on this page/).length).toBeGreaterThan(0);

    await user.click(screen.getByRole("button", { name: "Select visible packets" }));
    expect(
      (await screen.findAllByText(/2 selected across pages/)).length,
    ).toBeGreaterThan(0);

    await user.click(
      screen.getByText("Review selected packets and remove mistakes"),
    );
    expect(
      screen.getByRole("button", { name: "Remove packet 1 in batch 1 from selection" }),
    ).toBeInTheDocument();
    expect(
      screen.getByRole("button", { name: "Remove packet 2 in batch 2 from selection" }),
    ).toBeInTheDocument();

    await user.click(
      screen.getByRole("button", { name: "Remove packet 1 in batch 1 from selection" }),
    );
    expect(
      (await screen.findAllByText(/1 selected across pages/)).length,
    ).toBeGreaterThan(0);

    await user.click(screen.getByRole("button", { name: "Clear selection" }));
    await waitFor(() => {
      expect(
        screen.queryByRole("button", { name: "Confirm selected…" }),
      ).not.toBeInTheDocument();
    });
  });

  it("selects only visible packets with confirmable OCR suggestions", async () => {
    const suggestedPacket = {
      ...PACKET,
      id: 12,
      packet_index: 1,
      suggestion: { status: "suggested" },
      suggested_enrollment_id: 101,
      suggested_student_name: "Alex Doe",
    };
    stubApi({ packets: [PACKET, suggestedPacket] });
    const user = userEvent.setup();
    renderApp();

    await user.click(
      await screen.findByRole("button", {
        name: "Select visible packets with suggestions",
      }),
    );

    expect(
      (await screen.findAllByText(/1 selected across pages/)).length,
    ).toBeGreaterThan(0);
    expect(screen.getByRole("checkbox", { name: "Select packet 1 from batch 1" })).not.toBeChecked();
    expect(screen.getByRole("checkbox", { name: "Select packet 2 from batch 1" })).toBeChecked();
  });

  it("uses stored cross-page packet versions when confirming OCR suggestions", async () => {
    const suggestedPacket = {
      ...PACKET,
      suggestion: { status: "suggested" },
      suggested_enrollment_id: 101,
      suggested_student_name: "Alex Doe",
    };
    const secondPacket = {
      ...PACKET,
      id: 12,
      batch_id: 2,
      packet_index: 1,
    };
    let bulkBody: unknown;
    stubApi({
      packets: [suggestedPacket, secondPacket],
      pageSize: 1,
      totalCount: 51,
      onBulkMatch: (body) => {
        bulkBody = body;
      },
    });
    const user = userEvent.setup();
    renderApp();

    await user.click(
      await screen.findByRole("checkbox", { name: "Select packet 1 from batch 1" }),
    );
    await user.click(screen.getByRole("button", { name: "Next →" }));
    expect(
      await screen.findByRole("checkbox", { name: "Select packet 2 from batch 2" }),
    ).toBeInTheDocument();

    await user.click(
      screen.getByRole("button", { name: /Confirm 1 suggestion/ }),
    );

    await waitFor(() => {
      expect(bulkBody).toEqual({
        items: [
          {
            packet_id: 11,
            action: "confirm",
            enrollment_id: 101,
            expected_match_version: 1,
          },
        ],
      });
    });
    await waitFor(() => {
      expect(
        screen.queryByRole("button", { name: "Confirm selected…" }),
      ).not.toBeInTheDocument();
    });
  });

  it("keeps failed and unrelated selections available for recovery", async () => {
    const suggestedPacket = {
      ...PACKET,
      suggestion: { status: "suggested" },
      suggested_enrollment_id: 101,
      suggested_student_name: "Alex Doe",
    };
    const secondPacket = {
      ...PACKET,
      id: 12,
      batch_id: 2,
      packet_index: 1,
    };
    stubApi({
      packets: [suggestedPacket, secondPacket],
      pageSize: 1,
      totalCount: 51,
      bulkResponse: {
        results: [{ packet_id: 11, ok: false, conflict: true }],
        applied: 0,
        failed: 1,
      },
    });
    const user = userEvent.setup();
    renderApp();

    await user.click(
      await screen.findByRole("checkbox", { name: "Select packet 1 from batch 1" }),
    );
    await user.click(screen.getByRole("button", { name: "Next →" }));
    await user.click(
      await screen.findByRole("checkbox", { name: "Select packet 2 from batch 2" }),
    );
    expect(
      (await screen.findAllByText(/2 selected across pages/)).length,
    ).toBeGreaterThan(0);

    await user.click(
      screen.getByRole("button", { name: /Confirm 1 suggestion/ }),
    );

    expect(await screen.findByText(/1 packet failed/)).toBeInTheDocument();
    expect(screen.getByText(/conflict — the packet changed/)).toBeInTheDocument();
    expect(
      (await screen.findAllByText(/2 selected across pages/)).length,
    ).toBeGreaterThan(0);
    expect(
      screen.getByRole("button", { name: "Confirm selected…" }),
    ).toBeInTheDocument();
  });
});

describe("VerifyMatchesPage PDF viewer", () => {
  it("opens the full-window viewer at the clicked packet page", async () => {
    stubApi();
    const user = userEvent.setup();
    renderApp();

    await user.click(
      await screen.findByRole("button", { name: "Show packet pages" }),
    );
    await user.click(
      await screen.findByRole("button", {
        name: "View Packet 1 page 2 in PDF viewer",
      }),
    );

    expect(
      await screen.findByRole("dialog", { name: "PDF viewer — Packet 1" }),
    ).toBeInTheDocument();
    expect(await screen.findByText("page 2")).toBeInTheDocument();
    expect(screen.getByText("2 / 3")).toBeInTheDocument();
  });

  it("closes the viewer via the close button", async () => {
    stubApi();
    const user = userEvent.setup();
    renderApp();

    await user.click(
      await screen.findByRole("button", { name: "Show packet pages" }),
    );
    await user.click(
      await screen.findByRole("button", {
        name: "View Packet 1 page 1 in PDF viewer",
      }),
    );
    await screen.findByRole("dialog");

    await user.click(
      screen.getByRole("button", { name: "Close PDF viewer" }),
    );
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
  });
});

describe("VerifyMatchesPage status filter semantics", () => {
  it("renders filters as toggle buttons in a labelled group, not tabs", async () => {
    stubApi();
    renderApp();

    await screen.findByRole("button", { name: "Show packet pages" });

    const group = screen.getByRole("group", { name: "Status filter" });
    expect(group).toBeInTheDocument();
    expect(screen.queryByRole("tablist")).not.toBeInTheDocument();
    expect(screen.queryByRole("tab")).not.toBeInTheDocument();

    const all = screen.getByRole("button", { name: "All" });
    const unmatched = screen.getByRole("button", { name: "Unmatched" });
    const confirmed = screen.getByRole("button", { name: "Confirmed" });
    expect(all).toHaveAttribute("aria-pressed", "true");
    expect(unmatched).toHaveAttribute("aria-pressed", "false");
    expect(confirmed).toHaveAttribute("aria-pressed", "false");
    expect(all).not.toHaveAttribute("aria-selected");
  });

  it("activates filters with mouse and keyboard and updates pressed state", async () => {
    stubApi();
    const user = userEvent.setup();
    renderApp();

    await screen.findByRole("button", { name: "Show packet pages" });

    // Mouse activation.
    await user.click(screen.getByRole("button", { name: "Unmatched" }));
    expect(screen.getByRole("button", { name: "Unmatched" })).toHaveAttribute(
      "aria-pressed",
      "true",
    );
    expect(screen.getByRole("button", { name: "All" })).toHaveAttribute(
      "aria-pressed",
      "false",
    );

    // Keyboard activation with Enter.
    const confirmed = screen.getByRole("button", { name: "Confirmed" });
    confirmed.focus();
    expect(confirmed).toHaveFocus();
    await user.keyboard("{Enter}");
    expect(screen.getByRole("button", { name: "Confirmed" })).toHaveAttribute(
      "aria-pressed",
      "true",
    );
    expect(screen.getByRole("button", { name: "Unmatched" })).toHaveAttribute(
      "aria-pressed",
      "false",
    );

    // Keyboard activation with Space.
    const all = screen.getByRole("button", { name: "All" });
    all.focus();
    await user.keyboard(" ");
    expect(screen.getByRole("button", { name: "All" })).toHaveAttribute(
      "aria-pressed",
      "true",
    );
    expect(screen.getByRole("button", { name: "Confirmed" })).toHaveAttribute(
      "aria-pressed",
      "false",
    );
  });
});
