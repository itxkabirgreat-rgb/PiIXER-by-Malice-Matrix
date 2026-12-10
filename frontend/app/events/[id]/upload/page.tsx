"use client";

import React, { useCallback, useEffect, useState } from "react";
import Link from "next/link";
import { useParams } from "next/navigation";
import { ArrowLeft } from "lucide-react";
import { AppShell } from "@/components/AppShell";
import { BulkUploader } from "@/components/BulkUploader";
import { api, ApiClientError } from "@/lib/api";
import { formatBytes, formatDateTime } from "@/lib/format";
import type { EventItem, UploadBatchSummary } from "@/types/api";

export default function EventBulkUploadPage() {
  const params = useParams<{ id: string }>();
  const eventId = params.id;

  const [event, setEvent] = useState<EventItem | null>(null);
  const [batches, setBatches] = useState<UploadBatchSummary[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  const loadData = useCallback(async () => {
    try {
      const [ev, batchRes] = await Promise.all([
        api.getEvent(eventId),
        api.listUploadBatches(eventId, 10, 0),
      ]);
      setEvent(ev);
      setBatches(batchRes.items);
    } catch (err) {
      setError(err instanceof ApiClientError ? err.message : "Unable to load upload workspace");
    } finally {
      setLoading(false);
    }
  }, [eventId]);

  useEffect(() => {
    void loadData();
  }, [loadData]);

  return (
    <AppShell
      title={event ? `Upload Photos — ${event.name}` : "Bulk Photo Upload"}
      subtitle="Verify, hash, deduplicate, and persist photos directly to this event's storage provider."
      actions={
        <Link
          href={`/events/${eventId}`}
          className="inline-flex items-center gap-1.5 rounded-xl border border-slate-700 bg-[#0E1525] px-3.5 py-2 text-xs font-medium text-slate-200 hover:bg-slate-800"
        >
          <ArrowLeft className="h-3.5 w-3.5" />
          Back to Event
        </Link>
      }
    >
      {error ? (
        <div className="rounded-xl border border-rose-500/40 bg-rose-500/10 p-4 text-sm text-rose-200">
          {error}
        </div>
      ) : loading || !event ? (
        <div className="h-56 animate-pulse rounded-2xl border border-slate-800 bg-[#0E1525]" />
      ) : (
        <div className="space-y-6">
          <BulkUploader
            eventId={event.id}
            storageProvider={event.storage_provider}
            onBatchComplete={() => void loadData()}
          />

          <section className="space-y-3">
            <h2 className="text-base font-semibold text-white">Event Upload Batches</h2>
            {batches.length === 0 ? (
              <p className="rounded-2xl border border-slate-800 bg-[#0E1525] p-6 text-xs text-slate-400">
                No upload batches recorded for this event yet.
              </p>
            ) : (
              <div className="space-y-3">
                {batches.map((b) => (
                  <div
                    key={b.id}
                    className="flex flex-wrap items-center justify-between gap-3 rounded-2xl border border-slate-800 bg-[#0E1525] p-4 text-xs"
                  >
                    <div>
                      <p className="font-medium text-white">
                        {formatDateTime(b.created_at)} ·{" "}
                        <span className="font-mono uppercase text-blue-300">
                          {b.storage_provider}
                        </span>
                      </p>
                      <p className="mt-0.5 text-slate-400">
                        {b.total_files} files ({formatBytes(b.total_bytes)})
                      </p>
                    </div>
                    <div className="flex flex-wrap gap-2">
                      <span className="rounded-full bg-emerald-500/10 px-2.5 py-0.5 text-emerald-300">
                        {b.completed_files} uploaded
                      </span>
                      <span className="rounded-full bg-amber-500/10 px-2.5 py-0.5 text-amber-300">
                        {b.duplicate_files} duplicate
                      </span>
                      <span className="rounded-full bg-rose-500/10 px-2.5 py-0.5 text-rose-300">
                        {b.failed_files} failed
                      </span>
                    </div>
                  </div>
                ))}
              </div>
            )}
          </section>
        </div>
      )}
    </AppShell>
  );
}
