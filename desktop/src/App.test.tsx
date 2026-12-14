import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";
import { App } from "./App";
import { createBrowserClient, DemoCoreBackend } from "./api/demoBackend";
import { MESSAGES } from "./i18n/translations";

describe("REEF Desktop human-centered UI & safety invariants", () => {
  it("excludes internal spec codes and raw enum names from user-facing EN/ZH dictionaries", () => {
    const serialized = JSON.stringify(MESSAGES);
    for (const forbidden of ["B46", "B54", "B55", "B62", "B56", "emergency_stop", "sealed_member", "human_cancelled"]) {
      expect(serialized).not.toContain(forbidden);
    }
  });

  it("renders Chat as the calm home screen and supports sending messages and switching language", async () => {
    const user = userEvent.setup();
    const client = createBrowserClient(new DemoCoreBackend());
    render(<App clientOverride={client} />);

    // Default conversation loads with Markdown content
    expect(await screen.findByText(/Debian 13 guest setup/i)).toBeInTheDocument();

    // Send a message (updates both message stream and sidebar preview)
    const composer = screen.getByPlaceholderText(/Write a message/i);
    await user.type(composer, "Thanks Fern, looks clean!{Enter}");
    expect((await screen.findAllByText("Thanks Fern, looks clean!")).length).toBeGreaterThanOrEqual(1);

    // Switch language to Simplified Chinese
    await user.click(screen.getByLabelText("Toggle language"));
    expect(await screen.findByText("新成员审批")).toBeInTheDocument();
  });

  it("preserves original operation_id and offers lookup when conversation_send returns unknown", async () => {
    const user = userEvent.setup();
    const backend = new DemoCoreBackend();
    const baseClient = createBrowserClient(backend);
    const seenOps: string[] = [];

    const client = {
      ...baseClient,
      request: (async <T = Record<string, unknown>>(
        action: string,
        args: Record<string, unknown> = {},
        lane?: "normal" | "priority"
      ) => {
        if (action === "conversation_send") {
          const opId = String(args.operation_id);
          seenOps.push(opId);
          return {
            status: "unknown" as const,
            result: { operation_id: opId } as unknown as T,
            reason: "service_reply_unknown",
          };
        }
        return baseClient.request<T>(action, args, lane);
      }) as typeof baseClient.request,
    };

    render(<App clientOverride={client} />);
    expect(await screen.findByText(/Debian 13 guest setup/i)).toBeInTheDocument();

    const composer = screen.getByPlaceholderText(/Write a message/i);
    await user.type(composer, "Uncertain send test{Enter}");

    expect(await screen.findByText(/Message confirmation uncertain/i)).toBeInTheDocument();
    expect(seenOps).toHaveLength(1);
    expect(screen.getByText(new RegExp(seenOps[0]))).toBeInTheDocument();

    // Send button is disabled while original receipt is unresolved
    expect(screen.getByRole("button", { name: /^Send$/i })).toBeDisabled();
  });

  it("loads private reviewer note on demand and wipes it immediately on modal close", async () => {
    const user = userEvent.setup();
    const client = createBrowserClient(new DemoCoreBackend());
    render(<App clientOverride={client} />);

    await user.click(await screen.findByRole("button", { name: /New Members/i }));
    expect(await screen.findByRole("heading", { name: "Alder" })).toBeInTheDocument();

    // Reviewer note plaintext is NOT present in ordinary view
    expect(screen.queryByText(/Double-check Debian template headroom/i)).not.toBeInTheDocument();

    // Open ephemeral modal
    await user.click(screen.getByRole("button", { name: /View private reviewer note/i }));
    expect(await screen.findByText(/Double-check Debian template headroom/i)).toBeInTheDocument();

    // Close modal -> plaintext disappears immediately from DOM
    await user.click(screen.getAllByRole("button", { name: /^Close$/i })[0]);
    await waitFor(() => {
      expect(screen.queryByText(/Double-check Debian template headroom/i)).not.toBeInTheDocument();
    });
  });

  it("dispatches direct containment on priority lane and embeds VM hardware inside Members", async () => {
    const user = userEvent.setup();
    const backend = new DemoCoreBackend();
    const baseClient = createBrowserClient(backend);
    const requestSpy = vi.spyOn(baseClient, "request");

    render(<App clientOverride={baseClient} />);
    await user.click(await screen.findByRole("button", { name: /^Members$/i }));

    // Open embedded Environment (VM) tab for Linden (stopped)
    await user.click(await screen.findByRole("button", { name: /Linden/i }));
    await user.click(screen.getByRole("button", { name: /Environment \(VM\)/i }));
    expect(await screen.findByText(/Virtual Machine Hardware/i)).toBeInTheDocument();

    // Switch to Safety & Lifecycle and submit a priority temporary safeguard
    await user.click(screen.getByRole("button", { name: /Safety & Lifecycle/i }));
    const reasonInput = await screen.findByPlaceholderText(/Briefly describe why/i);
    await user.type(reasonInput, "check pause");
    await user.click(screen.getByRole("button", { name: /Apply safeguard/i }));

    await waitFor(() => {
      expect(requestSpy).toHaveBeenCalledWith(
        "lifecycle_control",
        expect.objectContaining({ action: "emergency_stop", reason: "check_pause" }),
        "priority"
      );
    });
  });
});
