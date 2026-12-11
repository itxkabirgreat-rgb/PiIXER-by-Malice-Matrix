"use client";

import React, { useCallback, useEffect, useState } from "react";
import { AlertTriangle, CheckCircle2, Clock3, RefreshCw, RotateCcw, ScanFace } from "lucide-react";
import { api, ApiClientError } from "@/lib/api";
import type { EventProcessingProgress, ProcessingJob } from "@/types/api";

type Props = { eventId: string };

export function EventProcessingPanel({ eventId }: Props) {
  const [progress, setProgress] = useState<EventProcessingProgress | null>(null);
  const [failedJobs, setFailedJobs] = useState<ProcessingJob[]>([]);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState<string | null>(null);

  const refresh = useCallback(async () => {
    try {
      const [nextProgress, jobs] = await Promise.all([
        api.getEventProcessingProgress(eventId),
        api.listEventProcessingJobs(eventId),
      ]);
      setProgress(nextProgress);
      setFailedJobs(jobs.items);
      setError(null);
    } catch (err) {
      setError(err instanceof ApiClientError ? err.message : "Could not load processing status.");
    }
  }, [eventId]);

  useEffect(() => {
    void refresh();
    const timer = window.setInterval(() => void refresh(), 15000);
    return () => window.clearInterval(timer);
  }, [refresh]);

  async function retry(photoId?: string) {
    const key = photoId ?? "all";
    setBusy(key);
    try {
      if (photoId) await api.retryPhotoProcessing(photoId);
      else await api.retryFailedEventJobs(eventId);
      await refresh();
    } catch (err) {
      setError(err instanceof ApiClientError ? err.message : "Could not enqueue processing retry.");
    } finally {
      setBusy(null);
    }
  }

  return (
    <section className="space-y-4 rounded-2xl border border-slate-800/90 bg-[#0E1525] p-5" aria-labelledby="processing-title">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h2 id="processing-title" className="text-base font-semibold text-white">Photo processing</h2>
          <p className="mt-1 text-xs text-slate-400">Face indexing status from the event processing API.</p>
        </div>
        <button type="button" onClick={() => void refresh()} className="inline-flex items-center gap-2 rounded-lg border border-slate-700 px-3 py-2 text-xs text-slate-200 hover:bg-slate-800">
          <RefreshCw className="h-3.5 w-3.5" /> Refresh
        </button>
      </div>

      {error ? <p role="alert" className="rounded-lg border border-rose-500/30 bg-rose-500/10 p-3 text-xs text-rose-200">{error}</p> : null}
      {!progress ? (
        <p className="text-sm text-slate-400">Loading processing status…</p>
      ) : (
        <>
          <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
            <Metric label="Completed" value={progress.completed + progress.completed_no_faces + progress.partially_completed} detail={`of ${progress.total_photos} photos`} icon={<CheckCircle2 className="h-4 w-4" />} />
            <Metric label="Waiting / running" value={progress.pending + progress.queued + progress.processing + progress.retrying} detail={`${progress.queued} queued · ${progress.processing} processing`} icon={<Clock3 className="h-4 w-4" />} />
            <Metric label="Faces indexed" value={progress.total_detected_faces} detail={`${progress.total_rejected_faces} rejected by quality checks`} icon={<ScanFace className="h-4 w-4" />} />
            <Metric label="Failed photos" value={progress.failed} detail={progress.failed ? "Review job errors below" : "No failed jobs"} icon={<AlertTriangle className="h-4 w-4" />} />
          </div>
          <div className="text-xs text-slate-400">
            API vision runtime: <span className={progress.worker_vision_health.healthy ? "text-emerald-300" : "text-amber-300"}>
              {progress.worker_vision_health.healthy ? "ready" : progress.worker_vision_health.degraded ? "degraded" : "not yet reported"}
            </span>
            {progress.worker_vision_health.reason ? <span> · {progress.worker_vision_health.reason}</span> : null}
            {progress.worker_vision_health.embedding_dimension ? <span> · {progress.worker_vision_health.embedding_dimension}-dimension embeddings</span> : null}
          </div>

          {failedJobs.length ? (
            <div className="space-y-2">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <h3 className="text-sm font-medium text-white">Failed jobs</h3>
                <button type="button" disabled={busy !== null} onClick={() => void retry()} className="inline-flex items-center gap-1.5 rounded-lg bg-blue-600 px-3 py-2 text-xs font-medium text-white disabled:opacity-50">
                  <RotateCcw className="h-3.5 w-3.5" /> Retry all
                </button>
              </div>
              {failedJobs.map((job) => (
                <div key={job.id} className="flex flex-wrap items-start justify-between gap-3 rounded-lg border border-slate-800 bg-[#070B14] p-3">
                  <div className="min-w-0">
                    <p className="truncate font-mono text-xs text-slate-200">{job.photo_id}</p>
                    <p className="mt-1 text-xs text-rose-300">{job.error_code || "processing_failed"}: {job.last_error || "No error details reported."}</p>
                    <p className="mt-1 text-[11px] text-slate-500">Attempts {job.attempts} / {job.max_attempts}</p>
                  </div>
                  <button type="button" disabled={busy !== null} onClick={() => void retry(job.photo_id)} className="rounded-lg border border-slate-700 px-3 py-1.5 text-xs text-slate-200 disabled:opacity-50">
                    {busy === job.photo_id ? "Queueing…" : "Retry"}
                  </button>
                </div>
              ))}
            </div>
          ) : null}
        </>
      )}
    </section>
  );
}

function Metric({ label, value, detail, icon }: { label: string; value: number; detail: string; icon: React.ReactNode }) {
  return (
    <div className="rounded-xl border border-slate-800 bg-[#070B14] p-3">
      <div className="flex items-center justify-between text-xs text-slate-400"><span>{label}</span>{icon}</div>
      <p className="mt-1 text-xl font-semibold text-white">{value}</p>
      <p className="text-[11px] text-slate-500">{detail}</p>
    </div>
  );
}
