import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import WorkspaceSwitcher, { WORKSPACE_SWITCHER_EVENT } from "./WorkspaceSwitcher";
import { WORKSPACE_SCOPE_KEY, getWorkspaceScope } from "../lib/workspaceScope";

const personal = {
  id: "ws-1", name: "Personnel", description: null, owner_id: "u1",
  is_default: true, role: "owner", member_count: 1,
};
const team = {
  id: "ws-2", name: "Thermo", description: null, owner_id: "u2",
  is_default: false, role: "editor", member_count: 3,
};

function mockFetch() {
  const fetchMock = vi.fn(async (url: string, init?: RequestInit) => {
    const method = init?.method ?? "GET";
    if (url === "/api/workspaces" && method === "GET") {
      return { ok: true, status: 200, json: async () => ({ workspaces: [personal, team], active_workspace_id: "ws-1" }) };
    }
    if (url === "/api/workspaces/ws-2/activate") {
      return { ok: true, status: 200, json: async () => ({ active_workspace_id: "ws-2", role: "editor" }) };
    }
    if (url === "/api/workspaces" && method === "POST") {
      const body = JSON.parse(String(init?.body ?? "{}")) as { name: string };
      return { ok: true, status: 201, json: async () => ({ ...team, id: "ws-3", name: body.name, role: "owner", member_count: 1 }) };
    }
    if (url === "/api/workspaces/ws-1/members" && method === "GET") {
      return { ok: true, status: 200, json: async () => ({
        current_user_id: "u1",
        members: [{ user_id: "u1", username: "alice", email: "alice@example.test", name: "Alice", role: "owner" }],
      }) };
    }
    if (url === "/api/workspaces/ws-1" && method === "PATCH") {
      const body = JSON.parse(String(init?.body ?? "{}")) as { name: string; description: string | null };
      return { ok: true, status: 200, json: async () => ({ ...personal, name: body.name, description: body.description }) };
    }
    return { ok: false, status: 404, json: async () => ({ detail: "not found" }) };
  });
  vi.stubGlobal("fetch", fetchMock);
  return fetchMock;
}

afterEach(() => {
  vi.unstubAllGlobals();
  localStorage.clear();
});

describe("WorkspaceSwitcher (#62 lot 1)", () => {
  it("defaults to Tous (unscoped) and filters+persist when picking a workspace", async () => {
    const fetchMock = mockFetch();
    render(<WorkspaceSwitcher />);
    const button = await screen.findByRole("button", { name: /workspaces\.switcherLabel/ });
    // Default rollout: no local scope = Tous, even though the server
    // reports an active workspace; nothing is hidden by surprise.
    expect(button).toHaveTextContent("workspaces.all");
    expect(getWorkspaceScope()).toBeNull();
    fireEvent.click(button);
    const all = await screen.findByRole("menuitemradio", { name: /workspaces\.all/ });
    expect(all).toHaveAttribute("aria-checked", "true");
    const item = await screen.findByRole("menuitemradio", { name: /Thermo/ });
    expect(item).toHaveAttribute("aria-checked", "false");
    fireEvent.click(item);
    await waitFor(() => expect(fetchMock).toHaveBeenCalledWith(
      "/api/workspaces/ws-2/activate",
      expect.objectContaining({ method: "POST" }),
    ));
    await waitFor(() => expect(button).toHaveTextContent("Thermo"));
    expect(localStorage.getItem(WORKSPACE_SCOPE_KEY)).toBe("ws-2");
    // Back to Tous: local filter cleared, no server call needed.
    fireEvent.click(button);
    fireEvent.click(await screen.findByRole("menuitemradio", { name: /workspaces\.all/ }));
    await waitFor(() => expect(button).toHaveTextContent("workspaces.all"));
    expect(getWorkspaceScope()).toBeNull();
  });

  it("restores a persisted scope and drops a stale one", async () => {
    localStorage.setItem(WORKSPACE_SCOPE_KEY, "ws-2");
    mockFetch();
    const { unmount } = render(<WorkspaceSwitcher />);
    const button = await screen.findByRole("button", { name: /workspaces\.switcherLabel/ });
    await waitFor(() => expect(button).toHaveTextContent("Thermo"));
    unmount();
    localStorage.setItem(WORKSPACE_SCOPE_KEY, "ws-gone");
    render(<WorkspaceSwitcher />);
    const button2 = await screen.findByRole("button", { name: /workspaces\.switcherLabel/ });
    await waitFor(() => expect(button2).toHaveTextContent("workspaces.all"));
    expect(getWorkspaceScope()).toBeNull();
  });

  it("opens from the keyboard-shortcut event and creates a workspace", async () => {
    const fetchMock = mockFetch();
    render(<WorkspaceSwitcher />);
    await screen.findByRole("button", { name: /workspaces\.switcherLabel/ });
    fireEvent(window, new CustomEvent(WORKSPACE_SWITCHER_EVENT));
    const input = await screen.findByLabelText("workspaces.newPlaceholder");
    fireEvent.change(input, { target: { value: "Recherche" } });
    fireEvent.click(screen.getByRole("button", { name: /workspaces\.create/ }));
    await waitFor(() => expect(fetchMock).toHaveBeenCalledWith(
      "/api/workspaces",
      expect.objectContaining({ method: "POST", body: JSON.stringify({ name: "Recherche" }) }),
    ));
    await waitFor(() => expect(screen.getByRole("button", { name: /workspaces\.switcherLabel/ })).toHaveTextContent("Recherche"));
    expect(localStorage.getItem(WORKSPACE_SCOPE_KEY)).toBe("ws-3");
  });

  it("renders the rail menu in a body portal, outside the clipping sidebar", async () => {
    // Regression (#178): the menu used to be absolutely positioned inside
    // the 58px overflow:hidden rail, so it existed in the DOM but was
    // clipped invisible. It must escape the sidebar entirely.
    mockFetch();
    const { container } = render(
      <nav className="pad-sidebar pad-sidebar--collapsed" style={{ overflow: "hidden", width: 58 }}>
        <WorkspaceSwitcher collapsed />
      </nav>,
    );
    const button = await screen.findByRole("button", { name: /workspaces\.switcherLabel/ });
    fireEvent.click(button);
    const menu = await screen.findByRole("menu");
    expect(menu.parentElement).toBe(document.body);
    expect(container.contains(menu)).toBe(false);
    expect(menu.closest(".pad-sidebar")).toBeNull();
    // Anchored with inline fixed coordinates, not left to CSS flow.
    expect(menu.style.top).not.toBe("");
    expect(menu.style.left).not.toBe("");
    expect(menu.style.width).toBe("248px");
    // Mousedown inside the portalled menu must not close it; outside must.
    fireEvent.mouseDown(menu);
    expect(screen.getByRole("menu")).toBe(menu);
    fireEvent.mouseDown(document.body);
    await waitFor(() => expect(screen.queryByRole("menu")).toBeNull());
  });

  it("the settings entry says sharing visibly, not only through an icon", async () => {
    mockFetch();
    render(<WorkspaceSwitcher />);
    fireEvent.click(await screen.findByRole("button", { name: /workspaces\.switcherLabel/ }));
    const gear = await screen.findByRole("button", { name: /settings\.manageLabel:Personnel/ });
    expect(gear).toHaveTextContent("workspaces.settings.shareShort");
  });

  it("gear opens workspace settings and a rename reflects in the menu", async () => {
    mockFetch();
    render(<WorkspaceSwitcher />);
    const button = await screen.findByRole("button", { name: /workspaces\.switcherLabel/ });
    fireEvent.click(button);
    fireEvent.click(await screen.findByRole("button", { name: /settings\.manageLabel:Personnel/ }));
    // Dialog (not the menu) with the member list.
    expect(await screen.findByRole("dialog")).toBeInTheDocument();
    expect(await screen.findByText("Alice")).toBeInTheDocument();
    expect(screen.queryByRole("menu")).toBeNull();
    fireEvent.change(screen.getByLabelText("workspaces.settings.nameLabel"), {
      target: { value: "Perso" },
    });
    fireEvent.click(screen.getByRole("button", { name: "common.save" }));
    fireEvent.click(screen.getAllByRole("button", { name: "common.close" }).at(-1)!);
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
    fireEvent.click(button);
    expect(await screen.findByRole("menuitemradio", { name: /Perso/ })).toBeInTheDocument();
  });

  it("stays invisible when the API is unavailable", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => ({ ok: false, status: 404, json: async () => ({}) })));
    const { container } = render(<WorkspaceSwitcher />);
    await waitFor(() => expect(container).toBeEmptyDOMElement());
  });
});
