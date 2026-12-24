import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import WorkspaceAccessSection from "./WorkspaceAccessSection";

/**
 * Access overview section (collaboration lot 1): renders the backend
 * answer read-only — full grantee detail on shareable pads, own access
 * only elsewhere, guest links, agents — and never invents a control
 * that would change a right. react-i18next is mocked globally, so
 * labels are their keys.
 */

const overview = {
  workspace: { id: "ws-1", name: "Team", my_role: "owner", can_govern: true },
  current_user_id: "u-alice",
  pads: [
    {
      pad_id: "pad-1",
      title: "Shared plan",
      pad_type: "document",
      folder: "Projet",
      sharing_policy: "whitelist",
      owner: { user_id: "u-alice", username: "alice", name: "Alice", email: null },
      can_share: true,
      my_access: {
        user_id: "u-alice", username: "alice", name: "Alice", email: null,
        role: "owner", source: "owner", folder: null, expires_at: null,
        granted_by: null, active: true,
      },
      access: [
        {
          user_id: "u-alice", username: "alice", name: "Alice", email: null,
          role: "owner", source: "owner", folder: null, expires_at: null,
          granted_by: null, active: true,
        },
        {
          user_id: "u-bob", username: "bob", name: "Bob", email: null,
          role: "editor", source: "pad", folder: null,
          expires_at: new Date(Date.now() + 10 * 24 * 60 * 60 * 1000).toISOString(),
          granted_by: { user_id: "u-alice", username: "alice", name: "Alice", email: null },
          active: true,
        },
        {
          user_id: "u-erin", username: "erin", name: "Erin", email: null,
          role: "commenter", source: "folder", folder: "Projet",
          expires_at: null, granted_by: null, active: true,
        },
      ],
      inactive_grants: [
        {
          user_id: "u-dave", username: "dave", name: "Dave", email: null,
          role: "editor", source: "pad", folder: null,
          expires_at: new Date(Date.now() - 24 * 60 * 60 * 1000).toISOString(), granted_by: null,
          active: false,
        },
      ],
      links: [
        {
          role: "viewer",
          target: { kind: "pad", pad_id: "pad-1", title: "Shared plan" },
          expires_at: null,
          created_by: { user_id: "u-alice", username: "alice", name: "Alice", email: null },
          created_at: null,
        },
      ],
    },
    {
      pad_id: "pad-2",
      title: "Bob shared notes",
      pad_type: "document",
      folder: null,
      sharing_policy: "whitelist",
      owner: { user_id: "u-bob", username: "bob", name: "Bob", email: null },
      can_share: false,
      my_access: {
        user_id: "u-alice", username: "alice", name: "Alice", email: null,
        role: "viewer", source: "pad", folder: null, expires_at: null,
        granted_by: null, active: true,
      },
      access: null,
      inactive_grants: null,
      links: null,
    },
  ],
  pads_offset: 0,
  pads_has_more: false,
  folder_links: [],
  agents: [
    {
      kind: "mcp",
      name: "bob-agent",
      owner: { user_id: "u-bob", username: "bob", name: "Bob", email: null },
      scopes: ["read", "write"],
      expires_at: null,
      require_approval: true,
      delegation_depth: 1,
      delegated: true,
      daily_call_limit: 100,
      daily_write_limit: 10,
      daily_pad_limit: null,
    },
  ],
};

afterEach(() => {
  vi.unstubAllGlobals();
});

describe("WorkspaceAccessSection (collaboration lot 1)", () => {
  it("stays closed until asked, then renders the exact access answer", async () => {
    const fetchMock = vi.fn(async (url: string) => {
      expect(url).toContain("/api/workspaces/ws-1/access");
      return { ok: true, status: 200, json: async () => overview };
    });
    vi.stubGlobal("fetch", fetchMock);
    render(<WorkspaceAccessSection workspaceId="ws-1" />);

    expect(screen.queryByText("Shared plan")).toBeNull();
    fireEvent.click(screen.getByText("workspaces.access.show"));

    await waitFor(() => expect(screen.getByText("Shared plan")).toBeTruthy());
    // Inheritance and direct grant are explained, expiry and granter named.
    expect(screen.getByText(/workspaces\.access\.sourceFolder/)).toBeTruthy();
    expect(screen.getAllByText(/workspaces\.access\.grantedBy/).length).toBeGreaterThan(0);
    expect(screen.getByText(/workspaces\.access\.expiredOn/)).toBeTruthy();
    // Guest link and agent mandate are visible, without any secret.
    expect(screen.getByText(/workspaces\.access\.linkPad/)).toBeTruthy();
    expect(screen.getByText("bob-agent")).toBeTruthy();
    expect(screen.getByText(/workspaces\.access\.agentDelegated/)).toBeTruthy();
    // Read-only pad: only my access, with the boundary explained.
    expect(screen.getByText("Bob shared notes")).toBeTruthy();
    expect(screen.getByText("workspaces.access.onlyMine")).toBeTruthy();
    // Access review flags the soon-expiring and the expired grant.
    expect(screen.getByText("workspaces.access.reviewTitle")).toBeTruthy();
    expect(screen.getByText(/workspaces\.access\.reviewExpires/)).toBeTruthy();
    expect(screen.getByText(/workspaces\.access\.reviewExpired/)).toBeTruthy();
    // Read-only section: no control that changes a right.
    expect(screen.queryByText("share.revokeLink")).toBeNull();
  });

  it("shows an error with retry when the overview cannot load", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn(async () => ({
        ok: false,
        status: 500,
        json: async () => ({ detail: "boom" }),
      })),
    );
    render(<WorkspaceAccessSection workspaceId="ws-1" />);
    fireEvent.click(screen.getByText("workspaces.access.show"));
    await waitFor(() =>
      expect(screen.getByText("workspaces.access.loadError")).toBeTruthy(),
    );
  });
});
