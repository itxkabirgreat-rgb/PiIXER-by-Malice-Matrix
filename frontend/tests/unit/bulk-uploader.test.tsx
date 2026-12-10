import React from "react";
import { describe, it, expect, vi } from "vitest";
import { render, screen, fireEvent, waitFor } from "@testing-library/react";
import { BulkUploader } from "@/components/BulkUploader";
import { ToastProvider } from "@/components/ToastProvider";
import { api } from "@/lib/api";

describe("BulkUploader", () => {
  it("stages files, submits batch upload, and displays per-file results", async () => {
    const spy = vi.spyOn(api, "uploadEventPhotosWithProgress").mockResolvedValue({
      batch_id: "batch-1",
      event_id: "evt-1",
      storage_provider: "local",
      status: "partial_failure",
      total_files: 2,
      completed_files: 1,
      duplicate_files: 1,
      failed_files: 0,
      total_bytes: 2048,
      items: [
        {
          id: "item-1",
          original_filename: "stage.jpg",
          status: "uploaded",
          file_hash: "a".repeat(64),
          file_size: 1024,
          photo_id: "photo-1",
          error_code: null,
          error_message: null,
          photo: null,
        },
        {
          id: "item-2",
          original_filename: "dup.jpg",
          status: "duplicate",
          file_hash: "b".repeat(64),
          file_size: 1024,
          photo_id: "photo-1",
          error_code: "duplicate_photo",
          error_message: "Exact photo hash already exists in this event",
          photo: null,
        },
      ],
    });

    const onDone = vi.fn();
    render(
      <ToastProvider>
        <BulkUploader eventId="evt-1" storageProvider="local" onBatchComplete={onDone} />
      </ToastProvider>,
    );

    const input = screen.getByLabelText("Select event photos") as HTMLInputElement;
    const f1 = new File(["img1"], "stage.jpg", { type: "image/jpeg" });
    const f2 = new File(["img2"], "dup.jpg", { type: "image/jpeg" });
    fireEvent.change(input, { target: { files: [f1, f2] } });

    expect(screen.getByText(/2 files staged/i)).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: /Upload Batch/i }));

    await waitFor(() => {
      expect(spy).toHaveBeenCalledTimes(1);
      expect(screen.getByText("1 Uploaded")).toBeInTheDocument();
      expect(screen.getByText("1 Duplicate")).toBeInTheDocument();
    });
    expect(onDone).toHaveBeenCalledTimes(1);
    spy.mockRestore();
  });
});
