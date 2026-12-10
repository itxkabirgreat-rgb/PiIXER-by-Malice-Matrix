"use client";

import React, { useEffect, useState } from "react";
import Link from "next/link";
import { useParams } from "next/navigation";
import { ArrowLeft } from "lucide-react";
import { AppShell } from "@/components/AppShell";
import { QrCodePanel } from "@/components/QrCodePanel";
import { api, ApiClientError } from "@/lib/api";
import type { EventItem, QRMetadata } from "@/types/api";

export default function EventQrPage() {
  const params = useParams<{ id: string }>();
  const eventId = params.id;
  const [event, setEvent] = useState<EventItem | null>(null);
  const [qr, setQr] = useState<QRMetadata | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    let active = true;
    async function load() {
      try {
        const ev = await api.getEvent(eventId);
        if (!active) return;
        setEvent(ev);
        if (ev.status !== "inactive") {
          const qrData = await api.getEventQr(eventId);
          if (active) setQr(qrData);
        }
      } catch (err) {
        if (active) {
          setError(err instanceof ApiClientError ? err.message : "Failed to load QR code");
        }
      } finally {
        if (active) setLoading(false);
      }
    }
    void load();
    return () => {
      active = false;
    };
  }, [eventId]);

  return (
    <AppShell
      title={event ? `QR Code — ${event.name}` : "Event QR Code"}
      subtitle="Distribute unique attendee scan links in PNG or SVG format and rotate compromised tokens."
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
        <div className="h-64 animate-pulse rounded-2xl border border-slate-800 bg-[#0E1525]" />
      ) : (
        <QrCodePanel eventId={event.id} initialQr={qr} eventStatus={event.status} onUpdated={setQr} />
      )}
    </AppShell>
  );
}
