import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import WorkspaceSettingsDialog from "./WorkspaceSettingsDialog";
import type { WorkspaceSummary } from "./WorkspaceSwitcher";
import { ConfirmProvider, ToastProvider } from "./primitives";

const workspace = (role: WorkspaceSummary["role"]): WorkspaceSummary => ({
  id: "ws-2",
  name: "Thermo",
  description: "Capteurs",
  owner_id: "u-owner",
  is_default: false,
  role,
  member_count: 3,
});

interface Member { user_id: string; username: string; email: string; name: string | null; role: string }

const baseMembers = (): Member[] => [
  { user_id: "u-owner", username: "alice", email: "alice@example.test", name: "Alice", role: "owner" },
  { user_id: "u-admin", username: "bob", email: "bob@example.test", name: "Bob", role: "admin" },
  { user_id: "u-editor", username: "carol", email: "carol@example.test", name: null, role: "editor" },
];

function mockFetch(currentUserId: string) {
  let members = baseMembers();
  const fetchMock = vi.fn(async (url: string, init?: RequestInit) => {
    const method = init?.method ?? "GET";
    const body = init?.body ? JSON.parse(String(init.body)) : {};
    if (url === "/api/workspaces/ws-2/members" && method === "GET") {
      return { ok: true, status: 200, json: async () => ({ members, current_user_id: currentUserId }) };
    }
    if (url === "/api/workspaces/ws-2" && method === "PATCH") {
      return { ok: true, status: 200, json: async () => ({ ...workspace("owner"), ...body, member_count: members.length }) };
    }
    if (url === "/api/workspaces/ws-2/members" && method === "POST") {
      if (body.email === "ghost@example.test") {
        return { ok: false, status: 404, json: async () => ({ detail: "User not found" }) };
      }
      if (members.some((m) => m.email === body.email)) {
        return { ok: false, status: 409, json: async () => ({ detail: "User is already a member" }) };
      }
      members = [...members, { user_id: "u-new", username: "dave", email: body.email, name: "Dave", role: body.role }];
      return { ok: true, status: 201, json: async () => ({ user_id: "u-new", role: body.role }) };
    }
    if (url.endsWith("/revocation-preview") && method === "GET") {
      return { ok: true, status: 200, json: async () => ({
        pad_grants: 2, folder_grants: 1, share_links: 1, credentials: 1,
        descendant_mandates: 1, pending_proposals: 3, own_pads_kept: 1,
      }) };
    }
    const memberMatch = url.match(/^\/api\/workspaces\/ws-2\/members\/(.+)$/);
    if (memberMatch && method === "PATCH") {
      members = members.map((m) => (m.user_id === memberMatch[1] ? { ...m, role: body.role } : m));
      return { ok: true, status: 200, json: async () => ({ user_id: memberMatch[1], role: body.role }) };
    }
    if (memberMatch && method === "DELETE") {
      members = members.filter((m) => m.user_id !== memberMatch[1]);
      return { ok: true, status: 204, json: async () => undefined };
    }
    return { ok: false, status: 404, json: async () => ({ detail: "not found" }) };
  });
  vi.stubGlobal("fetch", fetchMock);
  return fetchMock;
}

function renderDialog(role: WorkspaceSummary["role"]) {
  const onChanged = vi.fn();
  const onLeft = vi.fn();
  const onClose = vi.fn();
  render(
    <ToastProvider>
      <ConfirmProvider>
        <WorkspaceSettingsDialog
          workspace={workspace(role)}
          onClose={onClose}
          onChanged={onChanged}
          onLeft={onLeft}
        />
      </ConfirmProvider>
    </ToastProvider>,
  );
  return { onChanged, onLeft, onClose };
}

afterEach(() => {
  vi.unstubAllGlobals();
});

describe("WorkspaceSettingsDialog (#62 members UI)", () => {
  it("owner renames, re-roles, removes and adds members", async () => {
    const fetchMock = mockFetch("u-owner");
    const { onChanged } = renderDialog("owner");

    // Members load with the caller flagged; the owner row is a badge,
    // never a role select (the owner role cannot change).
    expect(await screen.findByText("Alice")).toBeInTheDocument();
    expect(screen.getByText("workspaces.settings.you")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /roleLabel:Alice/ })).toBeNull();

    // Rename + clear the description.
    const nameInput = screen.getByLabelText("workspaces.settings.nameLabel");
    fireEvent.change(nameInput, { target: { value: "Thermo Lab" } });
    fireEvent.change(screen.getByLabelText("workspaces.settings.descriptionLabel"), {
      target: { value: "" },
    });
    fireEvent.click(screen.getByRole("button", { name: "common.save" }));
    await waitFor(() => expect(fetchMock).toHaveBeenCalledWith(
      "/api/workspaces/ws-2",
      expect.objectContaining({
        method: "PATCH",
        body: JSON.stringify({ name: "Thermo Lab", description: null }),
      }),
    ));
    await waitFor(() => expect(onChanged).toHaveBeenCalledWith(
      expect.objectContaining({ name: "Thermo Lab", description: null }),
    ));

    // Re-role Carol editor -> viewer through her row select.
    const carolRow = screen.getByText("carol").closest("li")!;
    fireEvent.click(within(carolRow).getByRole("button", { name: /roleLabel:carol/ }));
    fireEvent.click(await within(carolRow).findByRole("option", { name: "workspaces.role.viewer" }));
    await waitFor(() => expect(fetchMock).toHaveBeenCalledWith(
      "/api/workspaces/ws-2/members/u-editor",
      expect.objectContaining({ method: "PATCH", body: JSON.stringify({ role: "viewer" }) }),
    ));

    // Remove Bob, behind the confirm dialog announcing the exact
    // revocation effect from the backend preview (collaboration lot 2).
    fireEvent.click(screen.getByRole("button", { name: /removeLabel:Bob/ }));
    expect(await screen.findByText(/workspaces\.settings\.removeEffect/))
      .toBeInTheDocument();
    expect(fetchMock.mock.calls.some(
      ([url]) => url === "/api/workspaces/ws-2/members/u-admin/revocation-preview",
    )).toBe(true);
    fireEvent.click(await screen.findByRole("button", { name: "workspaces.settings.removeConfirm" }));
    await waitFor(() => expect(fetchMock).toHaveBeenCalledWith(
      "/api/workspaces/ws-2/members/u-admin",
      expect.objectContaining({ method: "DELETE" }),
    ));
    await waitFor(() => expect(screen.queryByText("Bob")).toBeNull());

    // Add Dave by email; he appears in the list.
    fireEvent.change(screen.getByLabelText("workspaces.settings.addEmailLabel"), {
      target: { value: "dave@example.test" },
    });
    fireEvent.click(screen.getByRole("button", { name: /addButton/ }));
    expect(await screen.findByText("Dave")).toBeInTheDocument();

    // Unknown email and duplicate get their specific honest errors.
    const emailInput = screen.getByLabelText("workspaces.settings.addEmailLabel");
    fireEvent.change(emailInput, { target: { value: "ghost@example.test" } });
    fireEvent.click(screen.getByRole("button", { name: /addButton/ }));
    expect(await screen.findByText("workspaces.settings.addNotFound")).toBeInTheDocument();
    fireEvent.change(emailInput, { target: { value: "dave@example.test" } });
    fireEvent.click(screen.getByRole("button", { name: /addButton/ }));
    expect(await screen.findByText("workspaces.settings.addAlready")).toBeInTheDocument();

    // The owner never gets a leave button.
    expect(screen.queryByRole("button", { name: "workspaces.settings.leave" })).toBeNull();
  });

  it("admin manages editors but cannot touch admins or grant admin", async () => {
    mockFetch("u-admin");
    renderDialog("admin");
    expect(await screen.findByText("Bob")).toBeInTheDocument();
    // Own row and the owner row: badges, no controls.
    expect(screen.queryByRole("button", { name: /roleLabel:Bob/ })).toBeNull();
    expect(screen.queryByRole("button", { name: /removeLabel:Alice/ })).toBeNull();
    // Carol is manageable, but the role options stop at editor.
    const carolRow = screen.getByText("carol").closest("li")!;
    fireEvent.click(within(carolRow).getByRole("button", { name: /roleLabel:carol/ }));
    expect(await within(carolRow).findByRole("option", { name: "workspaces.role.editor" }))
      .toBeInTheDocument();
    expect(within(carolRow).queryByRole("option", { name: "workspaces.role.admin" })).toBeNull();
    fireEvent.keyDown(within(carolRow).getByRole("option", { name: "workspaces.role.editor" }), { key: "Escape" });
    // Add-role select likewise has no admin option.
    fireEvent.click(screen.getByRole("button", { name: /addRoleLabel/ }));
    expect(await screen.findByRole("option", { name: "workspaces.role.viewer" })).toBeInTheDocument();
    expect(screen.queryByRole("option", { name: "workspaces.role.admin" })).toBeNull();
  });

  it("viewer sees a read-only screen and can leave", async () => {
    const fetchMock = mockFetch("u-editor");
    const { onLeft, onClose } = renderDialog("viewer");
    expect(await screen.findByText("carol")).toBeInTheDocument();
    expect(screen.getByLabelText("workspaces.settings.nameLabel")).toBeDisabled();
    expect(screen.getByText("workspaces.settings.readOnlyHint")).toBeInTheDocument();
    expect(screen.queryByLabelText("workspaces.settings.addEmailLabel")).toBeNull();
    expect(screen.queryByRole("button", { name: /roleLabel/ })).toBeNull();

    fireEvent.click(screen.getByRole("button", { name: "workspaces.settings.leave" }));
    fireEvent.click(await screen.findByRole("button", { name: "workspaces.settings.leaveConfirm" }));
    await waitFor(() => expect(fetchMock).toHaveBeenCalledWith(
      "/api/workspaces/ws-2/members/u-editor",
      expect.objectContaining({ method: "DELETE" }),
    ));
    await waitFor(() => expect(onLeft).toHaveBeenCalledWith("ws-2"));
    expect(onClose).toHaveBeenCalled();
  });

  it("shows a retryable error when members cannot load", async () => {
    let calls = 0;
    vi.stubGlobal("fetch", vi.fn(async () => {
      calls += 1;
      if (calls <= 3) return { ok: false, status: 500, json: async () => ({ detail: "boom" }) };
      return {
        ok: true, status: 200,
        json: async () => ({ members: baseMembers(), current_user_id: "u-owner" }),
      };
    }));
    renderDialog("owner");
    expect(await screen.findByText("workspaces.settings.loadError", undefined, { timeout: 5000 })).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "common.retry" }));
    expect(await screen.findByText("Alice")).toBeInTheDocument();
  });
});
