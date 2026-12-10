import React from "react";
import { describe, it, expect, vi } from "vitest";
import { render, screen, fireEvent } from "@testing-library/react";
import { StorageSelectorCards } from "@/components/StorageSelectorCards";
import type { StorageProviderInfo } from "@/types/api";

const PROVIDERS: StorageProviderInfo[] = [
  {
    provider: "local",
    display_name: "LOCAL STORAGE",
    description: "Store event photographs on the computer or server running GRABPIC.",
    configured: true,
    available: true,
    healthy: true,
    missing_config: [],
    error_message: null,
    destination_summary: "/data/grabpic",
    details: {},
  },
  {
    provider: "s3",
    display_name: "CLOUD STORAGE",
    description: "Store photographs privately in a configured S3-compatible cloud bucket.",
    configured: false,
    available: false,
    healthy: false,
    missing_config: ["S3_ENDPOINT_URL", "S3_BUCKET_NAME"],
    error_message: "Cloud storage is not configured",
    destination_summary: "Not configured",
    details: {},
  },
];

describe("StorageSelectorCards", () => {
  it("shows unconfigured cloud storage as unavailable with missing config fields", () => {
    const onChange = vi.fn();
    render(
      <StorageSelectorCards providers={PROVIDERS} value="local" onChange={onChange} />,
    );

    expect(screen.getByText("LOCAL STORAGE")).toBeInTheDocument();
    expect(screen.getByText("CLOUD STORAGE")).toBeInTheDocument();
    expect(screen.getByText(/Missing config: S3_ENDPOINT_URL, S3_BUCKET_NAME/)).toBeInTheDocument();

    const cloudRadio = screen.getByRole("radio", { name: /CLOUD STORAGE/i });
    expect(cloudRadio).toBeDisabled();
    fireEvent.click(cloudRadio);
    expect(onChange).not.toHaveBeenCalled();
  });

  it("allows selecting cloud storage when configured and healthy, unless locked", () => {
    const healthyProviders = PROVIDERS.map((p) =>
      p.provider === "s3"
        ? { ...p, configured: true, available: true, healthy: true, missing_config: [], error_message: null }
        : p,
    );
    const onChange = vi.fn();
    const { rerender } = render(
      <StorageSelectorCards providers={healthyProviders} value="local" onChange={onChange} />,
    );

    const cloudRadio = screen.getByRole("radio", { name: /CLOUD STORAGE/i });
    fireEvent.click(cloudRadio);
    expect(onChange).toHaveBeenCalledWith("s3");

    onChange.mockClear();
    rerender(
      <StorageSelectorCards
        providers={healthyProviders}
        value="local"
        locked
        onChange={onChange}
      />,
    );
    expect(screen.getByText(/Storage provider is locked/i)).toBeInTheDocument();
    fireEvent.click(screen.getByRole("radio", { name: /CLOUD STORAGE/i }));
    expect(onChange).not.toHaveBeenCalled();
  });
});
