"use client";

import React, { useEffect, useState } from "react";
import Link from "next/link";
import { useParams } from "next/navigation";
import { Camera, CalendarDays, MapPin, AlertTriangle, Sparkles } from "lucide-react";
import { api, ApiClientError } from "@/lib/api";
import { formatDateTime } from "@/lib/format";
import type { EventPublicResponse } from "@/types/api";

export default function PublicEventStubPage() {
  const params = useParams<{ token: string }>();
  const token = params.token;

  const [event, setEvent] = useState<EventPublicResponse | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);

  useEffect(() => {
    let active = true;
    api
      .getPublicEvent(token)
      .then((res) => {
        if (active) setEvent(res);
      })
      .catch((err) => {
        if (active) {
          setError(
            err instanceof ApiClientError
              ? err.message
              : "This event QR link is invalid, revoked, or inactive.",
          );
        }
      })
      .finally(() => {
        if (active) setLoading(false);
      });
    return () => {
      active = false;
    };
  }, [token]);

  return (
    <div className="flex min-h-screen flex-col items-center justify-center bg-[#070B14] px-4 py-12 text-slate-100">
      <div className="w-full max-w-lg rounded-2xl border border-slate-800/90 bg-[#0E1525] p-8 shadow-2xl">
        <div className="flex items-center gap-2.5 border-b border-slate-800 pb-4">
          <span className="flex h-9 w-9 items-center justify-center rounded-xl bg-gradient-to-br from-blue-500 to-violet-600 text-white">
            <Camera className="h-5 w-5" />
          </span>
          <div>
            <p className="text-base font-semibold text-white">GRABPIC</p>
            <p className="text-xs text-slate-400">Attendee Event Portal</p>
          </div>
        </div>

        {loading ? (
          <div className="space-y-3 pt-6">
            <div className="h-6 w-2/3 animate-pulse rounded bg-slate-800" />
            <div className="h-4 w-1/2 animate-pulse rounded bg-slate-800" />
          </div>
        ) : error ? (
          <div className="mt-6 space-y-4">
            <div className="flex items-start gap-3 rounded-xl border border-rose-500/40 bg-rose-500/10 p-4 text-sm text-rose-200">
              <AlertTriangle className="mt-0.5 h-5 w-5 shrink-0 text-rose-400" />
              <div>
                <p className="font-semibold">Event Link Unavailable</p>
                <p className="mt-1 text-xs text-rose-200/80">{error}</p>
              </div>
            </div>
            <Link href="/" className="inline-block text-xs font-medium text-blue-400 hover:text-blue-300">
              ← Return to GRABPIC home
            </Link>
          </div>
        ) : event ? (
          <div className="mt-6 space-y-5">
            <div>
              <span className="inline-block rounded-full border border-emerald-500/30 bg-emerald-500/10 px-2.5 py-0.5 text-[11px] font-medium text-emerald-300">
                Verified Event Link
              </span>
              <h1 className="mt-2 text-2xl font-semibold text-white">{event.name}</h1>
              {event.description ? (
                <p className="mt-2 text-sm text-slate-300">{event.description}</p>
              ) : null}
            </div>

            <div className="space-y-2 rounded-xl border border-slate-800 bg-[#070B14] p-4 text-xs text-slate-300">
              <div className="flex items-center gap-2">
                <CalendarDays className="h-4 w-4 text-blue-400" />
                <span>{formatDateTime(event.event_date)}</span>
              </div>
              {event.location ? (
                <div className="flex items-center gap-2">
                  <MapPin className="h-4 w-4 text-violet-400" />
                  <span>{event.location}</span>
                </div>
              ) : null}
              <p className="pt-1 text-slate-400">
                Photographs indexed for this event: <strong>{event.photo_count}</strong>
              </p>
            </div>

            <div className="flex items-start gap-3 rounded-xl border border-blue-500/30 bg-blue-500/10 p-4 text-xs text-blue-200">
              <Sparkles className="mt-0.5 h-4 w-4 shrink-0 text-blue-400" />
              <p>
                Selfie-based face search will launch in <strong>Phase 2</strong>. Your QR token is
                verified and connected to the live event catalog.
              </p>
            </div>
          </div>
        ) : null}
      </div>
    </div>
  );
}
