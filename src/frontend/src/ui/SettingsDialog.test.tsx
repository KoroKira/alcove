import { describe, expect, it, vi } from "vitest";
import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import SettingsDialog from "./SettingsDialog";

describe("SettingsDialog language", () => {
  it("offers the five languages by native name, without flags, and persists the choice", async () => {
    const user = userEvent.setup();
    render(
      <QueryClientProvider client={new QueryClient()}>
        <SettingsDialog onClose={vi.fn()} />
      </QueryClientProvider>,
    );

    const select = await screen.findByLabelText("settings.language");
    expect(select).toHaveValue("fr");
    expect(screen.getAllByRole("option").map((option) => option.textContent)).toEqual([
      "Français (FR)",
      "English (EN)",
      "Deutsch (DE)",
      "Español (ES)",
      "中文 (ZH)",
    ]);
    expect(select.textContent).not.toMatch(/[\u{1F1E6}-\u{1F1FF}]/u);

    await user.selectOptions(select, "zh-CN");
    expect(localStorage.getItem("pad-ws-lang")).toBe("zh-CN");
  });
});
