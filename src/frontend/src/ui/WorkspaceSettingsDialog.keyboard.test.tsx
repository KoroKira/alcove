import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";
import WorkspaceSettingsDialog from "./WorkspaceSettingsDialog";
import WorkspaceSwitcher from "./WorkspaceSwitcher";
import type { WorkspaceSummary } from "./WorkspaceSwitcher";
import { ConfirmProvider, ToastProvider } from "./primitives";

const workspace: WorkspaceSummary = {
  id: "ws-2",
  name: "Thermo",
  description: "Capteurs",
  owner_id: "u-owner",
  is_default: false,
  role: "owner",
  member_count: 4,
};

interface Member { user_id: string; username: string; email: string; name: string | null; role: string }

const baseMembers = (): Member[] => [
  { user_id: "u-owner", username: "alice", email: "alice@example.test", name: "Alice", role: "owner" },
  { user_id: "u-admin", username: "bob", email: "bob@example.test", name: "Bob", role: "admin" },
  { user_id: "u-editor", username: "carol", email: "carol@example.test", name: null, role: "editor" },
  { user_id: "u-viewer", username: "dave", email: "dave@example.test", name: "Dave", role: "viewer" },
];

function mockFetch() {
  let members = baseMembers();
  const fetchMock = vi.fn(async (url: string, init?: RequestInit) => {
    const method = init?.method ?? "GET";
    if (url === "/api/workspaces" && method === "GET") {
      return { ok: true, status: 200, json: async () => ({ workspaces: [workspace], active_workspace_id: "ws-2" }) };
    }
    if (url === "/api/workspaces/ws-2/members" && method === "GET") {
      return { ok: true, status: 200, json: async () => ({ members, current_user_id: "u-owner" }) };
    }
    const memberMatch = url.match(/^\/api\/workspaces\/ws-2\/members\/(.+)$/);
    if (memberMatch && method === "DELETE") {
      members = members.filter((m) => m.user_id !== memberMatch[1]);
      return { ok: true, status: 204, json: async () => undefined };
    }
    return { ok: false, status: 404, json: async () => ({ detail: "not found" }) };
  });
  vi.stubGlobal("fetch", fetchMock);
  return fetchMock;
}

async function renderDialog() {
  const fetchMock = mockFetch();
  const onClose = vi.fn();
  const { container } = render(
    <ToastProvider>
      <ConfirmProvider>
        <WorkspaceSettingsDialog
          workspace={workspace}
          onClose={onClose}
          onChanged={vi.fn()}
          onLeft={vi.fn()}
        />
      </ConfirmProvider>
    </ToastProvider>,
  );
  await screen.findByText("Dave");
  const list = container.querySelector<HTMLElement>(".ws-settings__members")!;
  const rows = () => Array.from(list.querySelectorAll<HTMLElement>(".ws-settings__member"));
  expect(rows()).toHaveLength(4);
  return { fetchMock, onClose, rows };
}

const mutations = (fetchMock: ReturnType<typeof mockFetch>) =>
  fetchMock.mock.calls.filter(([, init]) => {
    const method = (init as RequestInit | undefined)?.method;
    return method && method !== "GET";
  });

afterEach(() => {
  vi.unstubAllGlobals();
  localStorage.clear();
});

describe("WorkspaceSettingsDialog keyboard navigation (#33)", () => {
  it("arrows walk the member rows, Home/End jump to the ends, no wrap-around", async () => {
    const { fetchMock, rows } = await renderDialog();
    const [alice, bob, carol, dave] = rows();

    // No extra Tab stop: rows are arrow-reachable only.
    expect(rows().every((row) => row.tabIndex === -1)).toBe(true);

    // Entry point a keyboard user already has: a row remove button.
    const removeBob = screen.getByRole("button", { name: /removeLabel:Bob/ });
    removeBob.focus();
    fireEvent.keyDown(removeBob, { key: "ArrowDown" });
    expect(document.activeElement).toBe(carol);
    fireEvent.keyDown(carol!, { key: "ArrowDown" });
    expect(document.activeElement).toBe(dave);
    fireEvent.keyDown(dave!, { key: "ArrowDown" });
    expect(document.activeElement).toBe(dave);
    fireEvent.keyDown(dave!, { key: "ArrowUp" });
    expect(document.activeElement).toBe(carol);
    fireEvent.keyDown(carol!, { key: "Home" });
    expect(document.activeElement).toBe(alice);
    fireEvent.keyDown(alice!, { key: "ArrowUp" });
    expect(document.activeElement).toBe(alice);
    fireEvent.keyDown(alice!, { key: "End" });
    expect(document.activeElement).toBe(dave);
    fireEvent.keyDown(dave!, { key: "Home" });
    fireEvent.keyDown(alice!, { key: "ArrowDown" });
    expect(document.activeElement).toBe(bob);

    // Navigation never removes or re-roles anyone.
    expect(mutations(fetchMock)).toHaveLength(0);
  });

  it("modified arrows are left alone", async () => {
    const { rows } = await renderDialog();
    const carol = rows()[2]!;

    carol.focus();
    for (const modifier of ["ctrlKey", "metaKey", "altKey"] as const) {
      expect(fireEvent.keyDown(carol, { key: "ArrowDown", [modifier]: true })).toBe(true);
      expect(document.activeElement).toBe(carol);
    }
    expect(fireEvent.keyDown(carol, { key: "Home", ctrlKey: true })).toBe(true);
    expect(document.activeElement).toBe(carol);
  });

  it("arrows inside the row role select stay with the select", async () => {
    const { rows } = await renderDialog();
    const carol = rows()[2]!;

    const trigger = within(carol).getByRole("button", { name: /roleLabel:carol/ });
    trigger.focus();
    fireEvent.keyDown(trigger, { key: "ArrowDown" });
    // The select opened its listbox; row navigation did not steal focus.
    expect(rows()).not.toContain(document.activeElement);
    const listbox = carol.querySelector<HTMLElement>(".ap-select__listbox");
    expect(listbox).not.toBeNull();
    const option = within(listbox!).getAllByRole("option")[0]!;
    fireEvent.keyDown(option, { key: "End" });
    expect(rows()).not.toContain(document.activeElement);
  });

  it("arrows in the add-by-email field and its role select stay theirs", async () => {
    const { rows } = await renderDialog();

    const email = screen.getByLabelText("workspaces.settings.addEmailLabel");
    email.focus();
    for (const key of ["ArrowDown", "ArrowUp", "Home", "End"]) {
      expect(fireEvent.keyDown(email, { key })).toBe(true);
      expect(document.activeElement).toBe(email);
    }

    const addRole = screen.getByRole("button", { name: /workspaces\.settings\.addRoleLabel/ });
    addRole.focus();
    fireEvent.keyDown(addRole, { key: "ArrowDown" });
    expect(rows()).not.toContain(document.activeElement);
  });

  it("removing from the keyboard lands on the next row, then the previous one for the last", async () => {
    const user = userEvent.setup();
    const { fetchMock, rows } = await renderDialog();

    const removeFrom = async (row: HTMLElement, name: RegExp) => {
      row.focus();
      // Tab from the row: its role select, then its remove button.
      await user.tab();
      await user.tab();
      expect(document.activeElement).toBe(screen.getByRole("button", { name }));
      await user.keyboard("{Enter}");
      const confirmBtn = await screen.findByRole("button", { name: "workspaces.settings.removeConfirm" });
      confirmBtn.focus();
      await user.keyboard("{Enter}");
    };

    // Carol (middle row) -> Dave takes her slot.
    await removeFrom(rows()[2]!, /removeLabel:carol/);
    await waitFor(() => expect(rows()).toHaveLength(3));
    await waitFor(() => expect(document.activeElement).toBe(rows()[2]));
    expect(rows()[2]).toHaveTextContent("Dave");

    // Dave is now the last row -> focus goes to the previous one, Bob.
    await removeFrom(rows()[2]!, /removeLabel:Dave/);
    await waitFor(() => expect(rows()).toHaveLength(2));
    await waitFor(() => expect(document.activeElement).toBe(rows()[1]));
    expect(rows()[1]).toHaveTextContent("Bob");

    // Bob was the last removable member: only the owner's own row is
    // left, focus lands there instead of <body>.
    await removeFrom(rows()[1]!, /removeLabel:Bob/);
    await waitFor(() => expect(rows()).toHaveLength(1));
    await waitFor(() => expect(document.activeElement).toBe(rows()[0]));
    expect(rows()[0]).toHaveTextContent("Alice");

    expect(mutations(fetchMock).map(([url]) => url)).toEqual([
      "/api/workspaces/ws-2/members/u-editor",
      "/api/workspaces/ws-2/members/u-viewer",
      "/api/workspaces/ws-2/members/u-admin",
    ]);
  });

  it("cancelling the removal keeps focus on the remove button", async () => {
    const user = userEvent.setup();
    const { fetchMock } = await renderDialog();

    const removeCarol = screen.getByRole("button", { name: /removeLabel:carol/ });
    removeCarol.focus();
    await user.keyboard("{Enter}");
    await screen.findByRole("button", { name: "workspaces.settings.removeConfirm" });
    await user.keyboard("{Escape}");
    await waitFor(() => expect(
      screen.queryByRole("button", { name: "workspaces.settings.removeConfirm" }),
    ).toBeNull());
    expect(document.activeElement).toBe(removeCarol);
    expect(mutations(fetchMock)).toHaveLength(0);
  });

  it("Escape from a row closes the dialog", async () => {
    const { onClose, rows } = await renderDialog();

    rows()[1]!.focus();
    fireEvent.keyDown(rows()[1]!, { key: "Escape" });
    expect(onClose).toHaveBeenCalledTimes(1);
  });

  it("closing the dialog with Escape gives focus back to the switcher button", async () => {
    const user = userEvent.setup();
    mockFetch();
    render(
      <ToastProvider>
        <ConfirmProvider>
          <WorkspaceSwitcher />
        </ConfirmProvider>
      </ToastProvider>,
    );
    const switcher = await screen.findByRole("button", { name: /workspaces\.switcherLabel/ });
    switcher.focus();
    await user.keyboard("{Enter}");
    const gear = await screen.findByRole("button", { name: /settings\.manageLabel:Thermo/ });
    gear.focus();
    await user.keyboard("{Enter}");
    const dialog = await screen.findByRole("dialog");
    await within(dialog).findByText("Dave");
    expect(dialog.contains(document.activeElement)).toBe(true);

    const row = dialog.querySelectorAll<HTMLElement>(".ws-settings__member")[2]!;
    row.focus();
    await user.keyboard("{Escape}");
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
    expect(document.activeElement).toBe(switcher);
  });
});
