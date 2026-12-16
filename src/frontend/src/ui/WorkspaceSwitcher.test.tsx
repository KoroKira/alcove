import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import WorkspaceSwitcher, { WORKSPACE_SWITCHER_EVENT } from "./WorkspaceSwitcher";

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
    return { ok: false, status: 404, json: async () => ({ detail: "not found" }) };
  });
  vi.stubGlobal("fetch", fetchMock);
  return fetchMock;
}

afterEach(() => vi.unstubAllGlobals());

describe("WorkspaceSwitcher (#62 lot 1)", () => {
  it("shows the active workspace and switches through the menu", async () => {
    const fetchMock = mockFetch();
    render(<WorkspaceSwitcher />);
    const button = await screen.findByRole("button", { name: /workspaces\.switcherLabel/ });
    expect(button).toHaveTextContent("Personnel");
    fireEvent.click(button);
    const item = await screen.findByRole("menuitemradio", { name: /Thermo/ });
    expect(item).toHaveAttribute("aria-checked", "false");
    fireEvent.click(item);
    await waitFor(() => expect(fetchMock).toHaveBeenCalledWith(
      "/api/workspaces/ws-2/activate",
      expect.objectContaining({ method: "POST" }),
    ));
    await waitFor(() => expect(button).toHaveTextContent("Thermo"));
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
  });

  it("stays invisible when the API is unavailable", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => ({ ok: false, status: 404, json: async () => ({}) })));
    const { container } = render(<WorkspaceSwitcher />);
    await waitFor(() => expect(container).toBeEmptyDOMElement());
  });
});
