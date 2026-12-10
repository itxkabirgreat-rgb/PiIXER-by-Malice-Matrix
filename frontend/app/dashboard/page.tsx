"use client";

import React, { useCallback, useEffect, useState } from "react";
import Link from "next/link";
import {
  CalendarDays,
  Image as ImageIcon,
  HardDrive,
  Clock,
  Plus,
  QrCode,
  UploadCloud,
  RefreshCw,
} from "lucide-react";
import { AppShell } from "@/components/AppShell";
import { api, ApiClientError } from "@/lib/api";
import { formatBytes, formatDateTime } from "@/lib/format";
import type { EventItem, StorageUsageResponse } from "@/types/api";

export default function DashboardPage() {
  const [events, setEvents] = useState<EventItem[]>([]);
  const [usage, setUsage] = useState<StorageUsageResponse | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  const loadData = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const [evRes, usageRes] = await Promise.all([api.listEvents(50, 0), api.getStorageUsage()]);
      setEvents(evRes.items);
      setUsage(usageRes);
    } catch (err) {
      setError(err instanceof ApiClientError ? err.message : "Unable to load dashboard data");
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    void loadData();
  }, [loadData]);

  const totalPhotos = usage?.organizer_total_photos ?? events.reduce((a, e) => a + e.photo_count, 0);
  const totalBytes = usage?.organizer_total_bytes ?? events.reduce((a, e) => a + e.storage_bytes, 0);
  const queuedJobs = events.reduce((a, e) => a + e.queued_jobs_count, 0);

  return (
    <AppShell
      title="Organizer Dashboard"
      subtitle="Live metrics from PostgreSQL and configured storage providers."
      actions={
        <>
          <button
            type="button"
            onClick={() => void loadData()}
            className="inline-flex items-center gap-1.5 rounded-xl border border-slate-700 bg-[#0E1525] px-3.5 py-2 text-xs font-medium text-slate-200 transition hover:bg-slate-800"
          >
            <RefreshCw className="h-3.5 w-3.5" />
            Refresh
          </button>
          <Link
            href="/events/new"
            className="inline-flex items-center gap-1.5 rounded-xl bg-gradient-to-r from-blue-600 to-violet-600 px-4 py-2 text-xs font-semibold text-white shadow hover:from-blue-500 hover:to-violet-500"
          >
            <Plus className="h-3.5 w-3.5" />
            Create Event
          </Link>
        </>
      }
    >
      {error ? (
        <div className="rounded-xl border border-rose-500/40 bg-rose-500/10 p-4 text-sm text-rose-200">
          {error}
        </div>
      ) : null}

      <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
        <div className="rounded-2xl border border-slate-800/90 bg-[#0E1525] p-5">
          <div className="flex items-center justify-between text-xs text-slate-400">
            <span>Total Events</span>
            <CalendarDays className="h-4 w-4 text-blue-400" />
          </div>
          <p className="mt-2 text-2xl font-semibold text-white">
            {loading ? "—" : events.length}
          </p>
        </div>

        <div className="rounded-2xl border border-slate-800/90 bg-[#0E1525] p-5">
          <div className="flex items-center justify-between text-xs text-slate-400">
            <span>Verified Photos</span>
            <ImageIcon className="h-4 w-4 text-violet-400" />
          </div>
          <p className="mt-2 text-2xl font-semibold text-white">
            {loading ? "—" : totalPhotos}
          </p>
        </div>

        <div className="rounded-2xl border border-slate-800/90 bg-[#0E1525] p-5">
          <div className="flex items-center justify-between text-xs text-slate-400">
            <span>Photo Storage Used</span>
            <HardDrive className="h-4 w-4 text-emerald-400" />
          </div>
          <p className="mt-2 text-2xl font-semibold text-white">
            {loading ? "—" : formatBytes(totalBytes)}
          </p>
        </div>

        <div className="rounded-2xl border border-slate-800/90 bg-[#0E1525] p-5">
          <div className="flex items-center justify-between text-xs text-slate-400">
            <span>Phase 2 AI Queue</span>
            <Clock className="h-4 w-4 text-amber-400" />
          </div>
          <p className="mt-2 text-2xl font-semibold text-white">
            {loading ? "—" : queuedJobs}
          </p>
        </div>
      </div>

      {/* Storage Providers Health Snapshot */}
      <section className="space-y-3">
        <div className="flex items-center justify-between">
          <h2 className="text-base font-semibold text-white">Storage Backends</h2>
          <Link href="/storage" className="text-xs font-medium text-blue-400 hover:text-blue-300">
            Manage storage →
          </Link>
        </div>
        <div className="grid gap-4 md:grid-cols-2">
          {loading || !usage ? (
            <>
              <div className="h-28 animate-pulse rounded-2xl border border-slate-800 bg-[#0E1525]" />
              <div className="h-28 animate-pulse rounded-2xl border border-slate-800 bg-[#0E1525]" />
            </>
          ) : (
            usage.providers.map((p) => (
              <div
                key={p.provider}
                className="rounded-2xl border border-slate-800/90 bg-[#0E1525] p-5"
              >
                <div className="flex items-center justify-between">
                  <p className="text-sm font-semibold text-white">
                    {p.provider === "local" ? "LOCAL STORAGE" : "CLOUD STORAGE (S3 / R2)"}
                  </p>
                  <span
                    className={`rounded-full px-2.5 py-0.5 text-[11px] font-medium ${
                      p.available
                        ? "border border-emerald-500/30 bg-emerald-500/10 text-emerald-300"
                        : "border border-slate-700 bg-slate-800 text-slate-300"
                    }`}
                  >
                    {p.available ? "Healthy" : p.configured ? "Unavailable" : "Not configured"}
                  </span>
                </div>
                <div className="mt-3 grid grid-cols-2 gap-2 text-xs text-slate-400">
                  <div>
                    <span className="block text-slate-500">Organizer Photos</span>
                    <span className="font-medium text-slate-200">
                      {p.database_photo_count} ({formatBytes(p.database_photo_bytes)})
                    </span>
                  </div>
                  <div>
                    <span className="block text-slate-500">Live Bucket/Root Objects</span>
                    <span className="font-medium text-slate-200">
                      {p.object_count} ({formatBytes(p.total_bytes)})
                    </span>
                  </div>
                </div>
                {p.error_message ? (
                  <p className="mt-2 text-xs text-slate-400">{p.error_message}</p>
                ) : null}
              </div>
            ))
          )}
        </div>
      </section>

      {/* Recent Events */}
      <section className="space-y-3">
        <div className="flex items-center justify-between">
          <h2 className="text-base font-semibold text-white">Recent Events</h2>
          <Link href="/events" className="text-xs font-medium text-blue-400 hover:text-blue-300">
            View all events →
          </Link>
        </div>

        {loading ? (
          <div className="h-44 animate-pulse rounded-2xl border border-slate-800 bg-[#0E1525]" />
        ) : events.length === 0 ? (
          <div className="rounded-2xl border border-dashed border-slate-800 bg-[#0E1525] p-10 text-center">
            <p className="text-base font-medium text-white">No events yet</p>
            <p className="mt-1 text-sm text-slate-400">
              Create your first event to choose a storage provider, generate a dynamic QR code, and
              upload photographs.
            </p>
            <Link
              href="/events/new"
              className="mt-4 inline-flex items-center gap-2 rounded-xl bg-blue-600 px-4 py-2 text-xs font-semibold text-white hover:bg-blue-500"
            >
              <Plus className="h-4 w-4" />
              Create Your First Event
            </Link>
          </div>
        ) : (
          <div className="grid gap-4 md:grid-cols-2">
            {events.slice(0, 6).map((ev) => (
              <div
                key={ev.id}
                className="flex flex-col justify-between rounded-2xl border border-slate-800/90 bg-[#0E1525] p-5 transition hover:border-slate-700"
              >
                <div>
                  <div className="flex items-start justify-between gap-2">
                    <Link
                      href={`/events/${ev.id}`}
                      className="text-base font-semibold text-white hover:text-blue-400"
                    >
                      {ev.name}
                    </Link>
                    <span
                      className={`shrink-0 rounded-full px-2 py-0.5 text-[11px] font-medium ${
                        ev.status === "active"
                          ? "border border-emerald-500/30 bg-emerald-500/10 text-emerald-300"
                          : "border border-slate-700 bg-slate-800 text-slate-300"
                      }`}
                    >
                      {ev.status}
                    </span>
                  </div>
                  <p className="mt-1 text-xs text-slate-400">
                    {formatDateTime(ev.event_date)} {ev.location ? `· ${ev.location}` : ""}
                  </p>
                </div>

                <div className="mt-4 flex flex-wrap items-center justify-between gap-2 border-t border-slate-800/80 pt-3 text-xs">
                  <span className="font-mono text-slate-300">
                    {ev.storage_provider.toUpperCase()} · {ev.photo_count} photos
                  </span>
                  <div className="flex items-center gap-2">
                    <Link
                      href={`/events/${ev.id}/upload`}
                      className="inline-flex items-center gap-1 rounded-lg border border-slate-700 px-2.5 py-1 text-slate-200 hover:bg-slate-800"
                    >
                      <UploadCloud className="h-3.5 w-3.5" />
                      Upload
                    </Link>
                    <Link
                      href={`/events/${ev.id}/qr`}
                      className="inline-flex items-center gap-1 rounded-lg border border-slate-700 px-2.5 py-1 text-slate-200 hover:bg-slate-800"
                    >
                      <QrCode className="h-3.5 w-3.5" />
                      QR
                    </Link>
                  </div>
                </div>
              </div>
            ))}
          </div>
        )}
      </section>
    </AppShell>
  );
}
