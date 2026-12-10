"use client";

import React, { useEffect, useState } from "react";
import Link from "next/link";
import { UploadCloud, CheckCircle2, Copy, AlertTriangle } from "lucide-react";
import { AppShell } from "@/components/AppShell";
import { api, ApiClientError } from "@/lib/api";
import { formatBytes, formatDateTime } from "@/lib/format";
import type { UploadBatchSummary } from "@/types/api";

export default function UploadHistoryPage() {
  const [batches, setBatches] = useState<UploadBatchSummary[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    let active = true;
    api
      .listUploadBatches(undefined, 50, 0)
      .then((res) => {
        if (active) setBatches(res.items);
      })
      .catch((err) => {
        if (active) {
          setError(err instanceof ApiClientError ? err.message : "Failed to load upload history");
        }
      })
      .finally(() => {
        if (active) setLoading(false);
      });
    return () => {
      active = false;
    };
  }, []);

  return (
    <AppShell
      title="Upload History"
      subtitle="Audit every bulk photo ingestion batch, duplicate skip, and validation outcome."
    >
      {error ? (
        <div className="rounded-xl border border-rose-500/40 bg-rose-500/10 p-4 text-sm text-rose-200">
          {error}
        </div>
      ) : loading ? (
        <div className="space-y-3">
          <div className="h-28 animate-pulse rounded-2xl border border-slate-800 bg-[#0E1525]" />
          <div className="h-28 animate-pulse rounded-2xl border border-slate-800 bg-[#0E1525]" />
        </div>
      ) : batches.length === 0 ? (
        <div className="rounded-2xl border border-dashed border-slate-800 bg-[#0E1525] p-12 text-center">
          <UploadCloud className="mx-auto h-8 w-8 text-slate-500" />
          <p className="mt-3 text-base font-medium text-white">No upload batches yet</p>
          <p className="mt-1 text-xs text-slate-400">
            Select an event and upload photographs to track progress and ingestion history here.
          </p>
        </div>
      ) : (
        <div className="space-y-4">
          {batches.map((b) => (
            <div
              key={b.id}
              className="rounded-2xl border border-slate-800/90 bg-[#0E1525] p-5 space-y-3"
            >
              <div className="flex flex-wrap items-center justify-between gap-3">
                <div>
                  <div className="flex items-center gap-2">
                    <Link
                      href={`/events/${b.event_id}`}
                      className="text-sm font-semibold text-white hover:text-blue-400"
                    >
                      {b.event_name || b.event_id}
                    </Link>
                    <span className="rounded-full border border-blue-500/30 bg-blue-500/10 px-2 py-0.5 font-mono text-[10px] uppercase text-blue-300">
                      {b.storage_provider}
                    </span>
                  </div>
                  <p className="mt-0.5 text-xs text-slate-400">
                    {formatDateTime(b.created_at)} · {b.total_files} files (
                    {formatBytes(b.total_bytes)})
                  </p>
                </div>
                <div className="flex flex-wrap gap-2 text-xs">
                  <span className="rounded-full bg-emerald-500/10 px-2.5 py-0.5 text-emerald-300">
                    {b.completed_files} Uploaded
                  </span>
                  <span className="rounded-full bg-amber-500/10 px-2.5 py-0.5 text-amber-300">
                    {b.duplicate_files} Duplicate
                  </span>
                  <span className="rounded-full bg-rose-500/10 px-2.5 py-0.5 text-rose-300">
                    {b.failed_files} Failed
                  </span>
                </div>
              </div>

              {b.items.length > 0 ? (
                <ul className="divide-y divide-slate-800/70 rounded-xl border border-slate-800 bg-[#070B14] text-xs">
                  {b.items.map((item, idx) => (
                    <li key={item.id || idx} className="flex items-center justify-between gap-2 px-3 py-2">
                      <span className="truncate text-slate-200">{item.original_filename}</span>
                      <span className="flex shrink-0 items-center gap-1.5">
                        {item.status === "uploaded" ? (
                          <span className="inline-flex items-center gap-1 text-emerald-400">
                            <CheckCircle2 className="h-3.5 w-3.5" />
                            Uploaded
                          </span>
                        ) : item.status === "duplicate" ? (
                          <span className="inline-flex items-center gap-1 text-amber-400">
                            <Copy className="h-3.5 w-3.5" />
                            Duplicate
                          </span>
                        ) : (
                          <span className="inline-flex items-center gap-1 text-rose-400">
                            <AlertTriangle className="h-3.5 w-3.5" />
                            {item.error_message || item.error_code || "Failed"}
                          </span>
                        )}
                      </span>
                    </li>
                  ))}
                </ul>
              ) : null}
            </div>
          ))}
        </div>
      )}
    </AppShell>
  );
}
