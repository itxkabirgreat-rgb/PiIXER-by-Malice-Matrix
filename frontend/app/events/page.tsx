"use client";

import React, { useCallback, useEffect, useState } from "react";
import Link from "next/link";
import { Plus, QrCode, UploadCloud, Settings, Trash2, Copy, Check } from "lucide-react";
import { AppShell } from "@/components/AppShell";
import { api, ApiClientError } from "@/lib/api";
import { formatBytes, formatDateTime } from "@/lib/format";
import type { EventItem } from "@/types/api";
import { useToast } from "@/components/ToastProvider";

export default function EventsListPage() {
  const [events, setEvents] = useState<EventItem[]>([]);
  const [loading, setLoading] = useState(true);
  const [confirmDeleteId, setConfirmDeleteId] = useState<string | null>(null);
  const [deleting, setDeleting] = useState(false);
  const [copiedId, setCopiedId] = useState<string | null>(null);
  const { pushToast } = useToast();

  const loadEvents = useCallback(async () => {
    setLoading(true);
    try {
      const res = await api.listEvents(100, 0);
      setEvents(res.items);
    } catch (err) {
      pushToast({
        title: "Failed to load events",
        description: err instanceof ApiClientError ? err.message : undefined,
        tone: "error",
      });
    } finally {
      setLoading(false);
    }
  }, [pushToast]);

  useEffect(() => {
    void loadEvents();
  }, [loadEvents]);

  async function handleCopyUrl(ev: EventItem) {
    if (!ev.public_url) return;
    await navigator.clipboard.writeText(ev.public_url);
    setCopiedId(ev.id);
    pushToast({ title: "Attendee link copied", tone: "success" });
    setTimeout(() => setCopiedId(null), 1800);
  }

  async function handleDelete(eventId: string) {
    setDeleting(true);
    try {
      const res = await api.deleteEvent(eventId);
      setConfirmDeleteId(null);
      pushToast({ title: "Event deleted", description: res.message, tone: "success" });
      await loadEvents();
    } catch (err) {
      pushToast({
        title: "Event deletion failed",
        description: err instanceof ApiClientError ? err.message : "Error removing event",
        tone: "error",
      });
    } finally {
      setDeleting(false);
    }
  }

  return (
    <AppShell
      title="Events"
      subtitle="Create, activate, upload photos, and manage attendee QR links."
      actions={
        <Link
          href="/events/new"
          className="inline-flex items-center gap-1.5 rounded-xl bg-gradient-to-r from-blue-600 to-violet-600 px-4 py-2 text-xs font-semibold text-white shadow hover:from-blue-500 hover:to-violet-500"
        >
          <Plus className="h-3.5 w-3.5" />
          New Event
        </Link>
      }
    >
      {loading ? (
        <div className="space-y-3">
          <div className="h-28 animate-pulse rounded-2xl border border-slate-800 bg-[#0E1525]" />
          <div className="h-28 animate-pulse rounded-2xl border border-slate-800 bg-[#0E1525]" />
        </div>
      ) : events.length === 0 ? (
        <div className="rounded-2xl border border-dashed border-slate-800 bg-[#0E1525] p-12 text-center">
          <p className="text-base font-semibold text-white">No events created yet</p>
          <p className="mt-1 text-sm text-slate-400">
            Start by configuring an event and selecting Local or Cloud storage.
          </p>
          <Link
            href="/events/new"
            className="mt-4 inline-flex items-center gap-2 rounded-xl bg-blue-600 px-4 py-2 text-xs font-semibold text-white hover:bg-blue-500"
          >
            <Plus className="h-4 w-4" />
            Create Event
          </Link>
        </div>
      ) : (
        <div className="space-y-4">
          {events.map((ev) => (
            <div
              key={ev.id}
              className="rounded-2xl border border-slate-800/90 bg-[#0E1525] p-5 transition hover:border-slate-700"
            >
              <div className="flex flex-col gap-4 lg:flex-row lg:items-center lg:justify-between">
                <div className="space-y-1">
                  <div className="flex flex-wrap items-center gap-2">
                    <Link
                      href={`/events/${ev.id}`}
                      className="text-lg font-semibold text-white hover:text-blue-400"
                    >
                      {ev.name}
                    </Link>
                    <span
                      className={`rounded-full px-2.5 py-0.5 text-[11px] font-medium ${
                        ev.status === "active"
                          ? "border border-emerald-500/30 bg-emerald-500/10 text-emerald-300"
                          : "border border-slate-700 bg-slate-800 text-slate-300"
                      }`}
                    >
                      {ev.status}
                    </span>
                    <span className="rounded-full border border-blue-500/30 bg-blue-500/10 px-2.5 py-0.5 font-mono text-[11px] text-blue-300">
                      {ev.storage_provider === "local" ? "LOCAL" : "CLOUD S3"}
                    </span>
                  </div>
                  <p className="text-xs text-slate-400">
                    {formatDateTime(ev.event_date)} {ev.location ? `· ${ev.location}` : ""} ·{" "}
                    {ev.photo_count} photos ({formatBytes(ev.storage_bytes)})
                  </p>
                </div>

                <div className="flex flex-wrap items-center gap-2">
                  {ev.public_url ? (
                    <button
                      type="button"
                      onClick={() => void handleCopyUrl(ev)}
                      className="inline-flex items-center gap-1.5 rounded-xl border border-slate-700 bg-slate-900 px-3 py-1.5 text-xs font-medium text-slate-200 hover:bg-slate-800"
                    >
                      {copiedId === ev.id ? (
                        <Check className="h-3.5 w-3.5 text-emerald-400" />
                      ) : (
                        <Copy className="h-3.5 w-3.5" />
                      )}
                      Copy URL
                    </button>
                  ) : null}
                  <Link
                    href={`/events/${ev.id}/upload`}
                    className="inline-flex items-center gap-1.5 rounded-xl border border-slate-700 bg-slate-900 px-3 py-1.5 text-xs font-medium text-slate-200 hover:bg-slate-800"
                  >
                    <UploadCloud className="h-3.5 w-3.5" />
                    Upload
                  </Link>
                  <Link
                    href={`/events/${ev.id}/qr`}
                    className="inline-flex items-center gap-1.5 rounded-xl border border-slate-700 bg-slate-900 px-3 py-1.5 text-xs font-medium text-slate-200 hover:bg-slate-800"
                  >
                    <QrCode className="h-3.5 w-3.5" />
                    QR
                  </Link>
                  <Link
                    href={`/events/${ev.id}/settings`}
                    className="inline-flex items-center gap-1.5 rounded-xl border border-slate-700 bg-slate-900 px-3 py-1.5 text-xs font-medium text-slate-200 hover:bg-slate-800"
                  >
                    <Settings className="h-3.5 w-3.5" />
                    Settings
                  </Link>
                  <button
                    type="button"
                    onClick={() => setConfirmDeleteId(ev.id)}
                    className="inline-flex items-center gap-1.5 rounded-xl border border-rose-500/30 bg-rose-500/10 px-3 py-1.5 text-xs font-medium text-rose-200 hover:bg-rose-500/20"
                  >
                    <Trash2 className="h-3.5 w-3.5" />
                    Delete
                  </button>
                </div>
              </div>

              {confirmDeleteId === ev.id ? (
                <div className="mt-4 flex flex-wrap items-center justify-between gap-3 rounded-xl border border-rose-500/40 bg-rose-500/10 p-3.5 text-xs">
                  <span className="text-rose-200">
                    Permanently delete <strong>{ev.name}</strong> and all {ev.photo_count} stored
                    photographs?
                  </span>
                  <div className="flex items-center gap-2">
                    <button
                      type="button"
                      disabled={deleting}
                      onClick={() => void handleDelete(ev.id)}
                      className="rounded-lg bg-rose-600 px-3 py-1.5 font-semibold text-white hover:bg-rose-500"
                    >
                      {deleting ? "Deleting..." : "Confirm Delete"}
                    </button>
                    <button
                      type="button"
                      onClick={() => setConfirmDeleteId(null)}
                      className="rounded-lg px-2.5 py-1.5 text-slate-300 hover:text-white"
                    >
                      Cancel
                    </button>
                  </div>
                </div>
              ) : null}
            </div>
          ))}
        </div>
      )}
    </AppShell>
  );
}
