import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import AboutAlcove from "./AboutAlcove";
import { APP_VERSION, shortBuildId } from "../lib/appVersion";

describe("AboutAlcove (#271)", () => {
  it("shows the running version and build in Settings", () => {
    render(<AboutAlcove />);
    expect(screen.getByTestId("about-alcove")).toBeInTheDocument();
    expect(screen.getByText(new RegExp(APP_VERSION.replace(/\./g, "\\."))))
      .toBeInTheDocument();
    expect(screen.getByText(new RegExp(shortBuildId()))).toBeInTheDocument();
  });
});
