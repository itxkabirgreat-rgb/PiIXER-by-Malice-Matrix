"use client";

import React, { useCallback, useEffect, useState } from "react";
import Link from "next/link";
import { useParams } from "next/navigation";
import { QrCode, UploadCloud, Settings, Trash2, Download, HardDrive } from "lucide-react";
import { AppShell } from "@/components/AppShell";
import { QrCodePanel } from "@/components/QrCodePanel";
import { EventProcessingPanel } from "@/components/EventProcessingPanel";
import { api, ApiClientError } from "@/lib/api";
import { formatBytes, formatDateTime } from "@/lib/format";
import type { EventItem, PhotoItem, QRMetadata } from "@/types/api";
import { useToast } from "@/components/ToastProvider";

export default function EventDetailPage() {
  const params = useParams<{ id: string }>();
  const eventId = params.id;
  const { pushToast } = useToast();

  const [event, setEvent] = useState<EventItem | null>(null);
  const [qr, setQr] = useState<QRMetadata | null>(null);
  const [photos, setPhotos] = useState<PhotoItem[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  const loadAll = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const [ev, photoRes] = await Promise.all([
        api.getEvent(eventId),
        api.listEventPhotos(eventId, 100, 0),
      ]);
      setEvent(ev);
      setPhotos(photoRes.items);
      if (ev.status !== "inactive") {
        try {
          setQr(await api.getEventQr(eventId));
        } catch {
          setQr(null);
        }
      } else {
        setQr(null);
      }
    } catch (err) {
      setError(err instanceof ApiClientError ? err.message : "Unable to load event");
    } finally {
      setLoading(false);
    }
  }, [eventId]);

  useEffect(() => {
    void loadAll();
  }, [loadAll]);

  async function handleDeletePhoto(photoId: string) {
    try {
      await api.deletePhoto(photoId);
      pushToast({ title: "Photo deleted", tone: "success" });
      await loadAll();
    } catch (err) {
      pushToast({
        title: "Delete failed",
        description: err instanceof ApiClientError ? err.message : undefined,
        tone: "error",
      });
    }
  }

  return (
    <AppShell
      title={event?.name || "Event Details"}
      subtitle={
        event
          ? `${formatDateTime(event.event_date)} ${event.location ? `· ${event.location}` : ""}`
          : "Loading event workspace..."
      }
      actions={
        event ? (
          <>
            <Link
              href={`/events/${event.id}/upload`}
              className="inline-flex items-center gap-1.5 rounded-xl bg-gradient-to-r from-blue-600 to-violet-600 px-3.5 py-2 text-xs font-semibold text-white shadow hover:from-blue-500 hover:to-violet-500"
            >
              <UploadCloud className="h-3.5 w-3.5" />
              Bulk Upload
            </Link>
            <Link
              href={`/events/${event.id}/qr`}
              className="inline-flex items-center gap-1.5 rounded-xl border border-slate-700 bg-[#0E1525] px-3.5 py-2 text-xs font-medium text-slate-200 hover:bg-slate-800"
            >
              <QrCode className="h-3.5 w-3.5" />
              QR Center
            </Link>
            <Link
              href={`/events/${event.id}/settings`}
              className="inline-flex items-center gap-1.5 rounded-xl border border-slate-700 bg-[#0E1525] px-3.5 py-2 text-xs font-medium text-slate-200 hover:bg-slate-800"
            >
              <Settings className="h-3.5 w-3.5" />
              Settings
            </Link>
          </>
        ) : null
      }
    >
      {error ? (
        <div className="rounded-xl border border-rose-500/40 bg-rose-500/10 p-4 text-sm text-rose-200">
          {error}
        </div>
      ) : loading || !event ? (
        <div className="space-y-4">
          <div className="h-32 animate-pulse rounded-2xl border border-slate-800 bg-[#0E1525]" />
          <div className="h-64 animate-pulse rounded-2xl border border-slate-800 bg-[#0E1525]" />
        </div>
      ) : (
        <div className="space-y-6">
          <div className="grid gap-4 sm:grid-cols-4">
            <div className="rounded-2xl border border-slate-800 bg-[#0E1525] p-4">
              <p className="text-xs text-slate-400">Status</p>
              <p className="mt-1 text-lg font-semibold capitalize text-white">{event.status}</p>
            </div>
            <div className="rounded-2xl border border-slate-800 bg-[#0E1525] p-4">
              <p className="text-xs text-slate-400">Storage Backend</p>
              <p className="mt-1 flex items-center gap-1.5 font-mono text-sm font-semibold text-blue-300">
                <HardDrive className="h-4 w-4" />
                {event.storage_provider === "local" ? "LOCAL" : "CLOUD S3"}
                {event.storage_locked ? " (Locked)" : ""}
              </p>
            </div>
            <div className="rounded-2xl border border-slate-800 bg-[#0E1525] p-4">
              <p className="text-xs text-slate-400">Verified Photos</p>
              <p className="mt-1 text-lg font-semibold text-white">{event.photo_count}</p>
            </div>
            <div className="rounded-2xl border border-slate-800 bg-[#0E1525] p-4">
              <p className="text-xs text-slate-400">Storage Footprint</p>
              <p className="mt-1 text-lg font-semibold text-white">
                {formatBytes(event.storage_bytes)}
              </p>
            </div>
          </div>

          <QrCodePanel eventId={event.id} initialQr={qr} eventStatus={event.status} onUpdated={setQr} />

          <EventProcessingPanel eventId={event.id} />

          <section className="space-y-3">
            <div className="flex items-center justify-between">
              <h2 className="text-base font-semibold text-white">
                Event Photographs ({photos.length})
              </h2>
              <Link
                href={`/events/${event.id}/upload`}
                className="text-xs font-medium text-blue-400 hover:text-blue-300"
              >
                Upload more photos →
              </Link>
            </div>

            {photos.length === 0 ? (
              <div className="rounded-2xl border border-dashed border-slate-800 bg-[#0E1525] p-10 text-center">
                <p className="text-sm font-medium text-white">No photos uploaded yet</p>
                <p className="mt-1 text-xs text-slate-400">
                  Bulk upload JPEG, PNG, or WebP photographs to generate thumbnails and queue them
                  for Phase 2 indexing.
                </p>
                <Link
                  href={`/events/${event.id}/upload`}
                  className="mt-4 inline-flex items-center gap-1.5 rounded-xl bg-blue-600 px-4 py-2 text-xs font-semibold text-white hover:bg-blue-500"
                >
                  <UploadCloud className="h-3.5 w-3.5" />
                  Upload Photos
                </Link>
              </div>
            ) : (
              <div className="grid gap-4 sm:grid-cols-2 md:grid-cols-3 lg:grid-cols-4">
                {photos.map((photo) => (
                  <div
                    key={photo.id}
                    className="overflow-hidden rounded-2xl border border-slate-800/90 bg-[#0E1525]"
                  >
                    <div className="aspect-[4/3] bg-[#070B14]">
                      {/* eslint-disable-next-line @next/next/no-img-element */}
                      <img
                        src={photo.thumbnail_url || photo.download_url}
                        alt={photo.original_filename}
                        className="h-full w-full object-cover"
                      />
                    </div>
                    <div className="space-y-2 p-3">
                      <p className="truncate text-xs font-medium text-slate-100">
                        {photo.original_filename}
                      </p>
                      <div className="flex items-center justify-between text-[11px] text-slate-400">
                        <span>
                          {photo.width}×{photo.height} · {formatBytes(photo.file_size)}
                        </span>
                        <span className="rounded bg-slate-800 px-1.5 py-0.5 font-mono text-[10px] text-violet-300">
                          {photo.processing_status}
                        </span>
                      </div>
                      <div className="flex items-center justify-between border-t border-slate-800 pt-2 text-xs">
                        <a
                          href={`${photo.download_url}&download=true`}
                          className="inline-flex items-center gap-1 text-blue-400 hover:text-blue-300"
                        >
                          <Download className="h-3.5 w-3.5" />
                          Original
                        </a>
                        <button
                          type="button"
                          onClick={() => void handleDeletePhoto(photo.id)}
                          aria-label={`Delete ${photo.original_filename}`}
                          className="inline-flex items-center gap-1 text-rose-400 hover:text-rose-300"
                        >
                          <Trash2 className="h-3.5 w-3.5" />
                          Delete
                        </button>
                      </div>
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
