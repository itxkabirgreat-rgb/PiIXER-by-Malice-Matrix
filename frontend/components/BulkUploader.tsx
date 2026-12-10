"use client";

import React, { useRef, useState } from "react";
import {
  UploadCloud,
  FileImage,
  CheckCircle2,
  AlertTriangle,
  Copy,
  Trash2,
} from "lucide-react";
import { api, ApiClientError } from "@/lib/api";
import { formatBytes } from "@/lib/format";
import type { BatchUploadResponse, StorageProvider } from "@/types/api";
import { useToast } from "@/components/ToastProvider";

const ACCEPTED_TYPES = ["image/jpeg", "image/png", "image/webp"];

export function BulkUploader({
  eventId,
  storageProvider,
  onBatchComplete,
}: {
  eventId: string;
  storageProvider: StorageProvider;
  onBatchComplete?: (result: BatchUploadResponse) => void;
}) {
  const inputRef = useRef<HTMLInputElement | null>(null);
  const [selectedFiles, setSelectedFiles] = useState<File[]>([]);
  const [dragging, setDragging] = useState(false);
  const [uploading, setUploading] = useState(false);
  const [progress, setProgress] = useState(0);
  const [lastResult, setLastResult] = useState<BatchUploadResponse | null>(null);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);
  const { pushToast } = useToast();

  function addFiles(list: FileList | File[]) {
    const incoming = Array.from(list);
    if (incoming.length === 0) return;
    setSelectedFiles((prev) => {
      const seen = new Set(prev.map((f) => `${f.name}:${f.size}:${f.lastModified}`));
      const next = [...prev];
      for (const f of incoming) {
        const sig = `${f.name}:${f.size}:${f.lastModified}`;
        if (!seen.has(sig)) {
          next.push(f);
          seen.add(sig);
        }
      }
      return next;
    });
    setErrorMsg(null);
  }

  function removeFile(idx: number) {
    setSelectedFiles((prev) => prev.filter((_, i) => i !== idx));
  }

  async function handleUpload() {
    if (selectedFiles.length === 0) return;
    setUploading(true);
    setProgress(0);
    setErrorMsg(null);
    try {
      const result = await api.uploadEventPhotosWithProgress(eventId, selectedFiles, setProgress);
      setLastResult(result);
      setSelectedFiles([]);
      onBatchComplete?.(result);
      pushToast({
        title: `Upload batch ${result.status.replace("_", " ")}`,
        description: `${result.completed_files} uploaded, ${result.duplicate_files} duplicate, ${result.failed_files} failed`,
        tone: result.failed_files > 0 && result.completed_files === 0 ? "error" : "success",
      });
    } catch (err) {
      const msg = err instanceof ApiClientError ? err.message : "Upload failed";
      setErrorMsg(msg);
      pushToast({ title: "Bulk upload failed", description: msg, tone: "error" });
    } finally {
      setUploading(false);
    }
  }

  const totalBytes = selectedFiles.reduce((acc, f) => acc + f.size, 0);

  return (
    <div className="space-y-5">
      <div
        onDragOver={(e) => {
          e.preventDefault();
          setDragging(true);
        }}
        onDragLeave={() => setDragging(false)}
        onDrop={(e) => {
          e.preventDefault();
          setDragging(false);
          if (e.dataTransfer.files) {
            addFiles(e.dataTransfer.files);
          }
        }}
        className={`flex flex-col items-center justify-center rounded-2xl border-2 border-dashed p-8 text-center transition ${
          dragging
            ? "border-blue-500 bg-blue-500/10"
            : "border-slate-700/90 bg-[#0E1525] hover:border-slate-600"
        }`}
      >
        <div className="flex h-12 w-12 items-center justify-center rounded-2xl bg-blue-500/15 text-blue-400">
          <UploadCloud className="h-6 w-6" />
        </div>
        <h3 className="mt-3 text-base font-semibold text-white">
          Drop event photographs here or browse files
        </h3>
        <p className="mt-1 text-xs text-slate-400">
          Supports JPEG, JPG, PNG, and WebP. Destination:{" "}
          <span className="font-semibold text-slate-200">
            {storageProvider === "local" ? "Local Server Storage" : "Private Cloud S3 / R2"}
          </span>
        </p>

        <input
          ref={inputRef}
          type="file"
          multiple
          accept={ACCEPTED_TYPES.join(",")}
          aria-label="Select event photos"
          className="hidden"
          onChange={(e) => {
            if (e.target.files) addFiles(e.target.files);
            e.target.value = "";
          }}
        />
        <button
          type="button"
          disabled={uploading}
          onClick={() => inputRef.current?.click()}
          className="mt-4 rounded-xl border border-slate-700 bg-slate-800 px-4 py-2 text-xs font-medium text-slate-100 transition hover:bg-slate-700"
        >
          Choose Images
        </button>
      </div>

      {errorMsg ? (
        <div
          role="alert"
          className="flex items-start gap-2.5 rounded-xl border border-rose-500/40 bg-rose-500/10 p-3.5 text-sm text-rose-200"
        >
          <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0 text-rose-400" />
          <span>{errorMsg}</span>
        </div>
      ) : null}

      {selectedFiles.length > 0 ? (
        <div className="rounded-2xl border border-slate-800 bg-[#0E1525] p-5 space-y-4">
          <div className="flex flex-wrap items-center justify-between gap-3">
            <div>
              <p className="text-sm font-semibold text-white">
                {selectedFiles.length} file{selectedFiles.length === 1 ? "" : "s"} staged (
                {formatBytes(totalBytes)})
              </p>
              <p className="text-xs text-slate-400">
                SHA-256 deduplication and Pillow verification run automatically per file.
              </p>
            </div>
            <div className="flex items-center gap-2">
              <button
                type="button"
                disabled={uploading}
                onClick={() => setSelectedFiles([])}
                className="rounded-xl border border-slate-700 px-3 py-2 text-xs font-medium text-slate-300 hover:bg-slate-800"
              >
                Clear
              </button>
              <button
                type="button"
                disabled={uploading}
                onClick={handleUpload}
                className="rounded-xl bg-gradient-to-r from-blue-600 to-violet-600 px-4 py-2 text-xs font-semibold text-white shadow hover:from-blue-500 hover:to-violet-500 disabled:opacity-60"
              >
                {uploading ? `Uploading (${progress}%)...` : "Upload Batch"}
              </button>
            </div>
          </div>

          {uploading ? (
            <div className="space-y-1.5">
              <div className="h-2 w-full overflow-hidden rounded-full bg-slate-800">
                <div
                  className="h-full bg-gradient-to-r from-blue-500 to-violet-500 transition-all"
                  style={{ width: `${progress}%` }}
                />
              </div>
              <p className="text-right font-mono text-xs text-slate-400">{progress}%</p>
            </div>
          ) : null}

          <ul className="divide-y divide-slate-800/80 rounded-xl border border-slate-800 bg-[#070B14]">
            {selectedFiles.map((file, idx) => (
              <li
                key={`${file.name}-${file.size}-${idx}`}
                className="flex items-center justify-between gap-3 px-3.5 py-2.5 text-xs"
              >
                <div className="flex min-w-0 items-center gap-2.5">
                  <FileImage className="h-4 w-4 shrink-0 text-blue-400" />
                  <span className="truncate font-medium text-slate-200">{file.name}</span>
                  <span className="shrink-0 text-slate-500">{formatBytes(file.size)}</span>
                </div>
                <button
                  type="button"
                  disabled={uploading}
                  aria-label={`Remove ${file.name}`}
                  onClick={() => removeFile(idx)}
                  className="rounded-md p-1 text-slate-400 hover:bg-slate-800 hover:text-rose-300"
                >
                  <Trash2 className="h-3.5 w-3.5" />
                </button>
              </li>
            ))}
          </ul>
        </div>
      ) : null}

      {lastResult ? (
        <div className="rounded-2xl border border-slate-800 bg-[#0E1525] p-5 space-y-3">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <h4 className="text-sm font-semibold text-white">Latest Batch Summary</h4>
            <div className="flex flex-wrap gap-2 text-xs">
              <span className="rounded-full border border-emerald-500/30 bg-emerald-500/10 px-2.5 py-0.5 text-emerald-300">
                {lastResult.completed_files} Uploaded
              </span>
              <span className="rounded-full border border-amber-500/30 bg-amber-500/10 px-2.5 py-0.5 text-amber-300">
                {lastResult.duplicate_files} Duplicate
              </span>
              <span className="rounded-full border border-rose-500/30 bg-rose-500/10 px-2.5 py-0.5 text-rose-300">
                {lastResult.failed_files} Failed
              </span>
            </div>
          </div>

          <ul className="divide-y divide-slate-800/80 rounded-xl border border-slate-800 bg-[#070B14]">
            {lastResult.items.map((item, idx) => (
              <li key={idx} className="flex items-center justify-between gap-3 px-3.5 py-2.5 text-xs">
                <div className="min-w-0">
                  <p className="truncate font-medium text-slate-200">{item.original_filename}</p>
                  {item.error_message ? (
                    <p className="mt-0.5 text-[11px] text-slate-400">{item.error_message}</p>
                  ) : null}
                </div>
                {item.status === "uploaded" ? (
                  <span className="inline-flex shrink-0 items-center gap-1 text-emerald-400">
                    <CheckCircle2 className="h-3.5 w-3.5" />
                    Queued
                  </span>
                ) : item.status === "duplicate" ? (
                  <span className="inline-flex shrink-0 items-center gap-1 text-amber-400">
                    <Copy className="h-3.5 w-3.5" />
                    Duplicate
                  </span>
                ) : (
                  <span className="inline-flex shrink-0 items-center gap-1 text-rose-400">
                    <AlertTriangle className="h-3.5 w-3.5" />
                    {item.error_code || "Failed"}
                  </span>
                )}
              </li>
            ))}
          </ul>
        </div>
      ) : null}
    </div>
  );
}
