"use client";

import React, { FormEvent, useEffect, useState } from "react";
import Link from "next/link";
import Image from "next/image";
import { useParams } from "next/navigation";
import { AlertTriangle, Camera, CalendarDays, MapPin, Search, ShieldCheck } from "lucide-react";
import { api, ApiClientError } from "@/lib/api";
import { formatDateTime } from "@/lib/format";
import type { EventPublicResponse, SearchResultsResponse } from "@/types/api";

export default function PublicEventPage() {
  const params = useParams<{ token: string }>();
  const eventToken = params.token;
  const [event, setEvent] = useState<EventPublicResponse | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);
  const [accepted, setAccepted] = useState(false);
  const [selfie, setSelfie] = useState<File | null>(null);
  const [searching, setSearching] = useState(false);
  const [results, setResults] = useState<SearchResultsResponse | null>(null);

  useEffect(() => {
    let active = true;
    api.getPublicEvent(eventToken)
      .then((response) => { if (active) setEvent(response); })
      .catch((err) => {
        if (active) setError(err instanceof ApiClientError ? err.message : "This event link is invalid, revoked, or inactive.");
      })
      .finally(() => { if (active) setLoading(false); });
    return () => { active = false; };
  }, [eventToken]);

  async function submitSearch(eventForm: FormEvent<HTMLFormElement>) {
    eventForm.preventDefault();
    setError(null);
    setResults(null);
    if (!accepted) { setError("Please review and accept the face-search notice before continuing."); return; }
    if (!selfie) { setError("Choose a selfie to search this event."); return; }
    if (!event) return;
    setSearching(true);
    try {
      const consent = await api.recordPublicConsent(
        event.public_slug,
        eventToken,
        event.consent_notice.consent_version,
      );
      const response = await api.searchPublicEvent(
        event.public_slug,
        eventToken,
        consent.search_token,
        selfie,
      );
      setResults(response);
    } catch (err) {
      setError(err instanceof ApiClientError ? err.message : "The search could not be completed. Please try again.");
    } finally {
      setSearching(false);
    }
  }

  return (
    <main className="flex min-h-screen flex-col items-center bg-[#070B14] px-4 py-10 text-slate-100">
      <div className="my-auto w-full max-w-2xl rounded-2xl border border-slate-800/90 bg-[#0E1525] p-6 shadow-2xl sm:p-8">
        <div className="flex items-center gap-2.5 border-b border-slate-800 pb-4">
          <span className="flex h-9 w-9 items-center justify-center rounded-xl bg-gradient-to-br from-blue-500 to-violet-600 text-white"><Camera className="h-5 w-5" /></span>
          <div><p className="text-base font-semibold text-white">GRABPIC</p><p className="text-xs text-slate-400">Attendee Event Photo Search</p></div>
        </div>

        {loading ? <p className="py-8 text-sm text-slate-400">Checking event link…</p> : null}
        {error && !event ? (
          <div role="alert" className="mt-6 rounded-xl border border-rose-500/40 bg-rose-500/10 p-4 text-sm text-rose-200">
            <p className="flex items-center gap-2 font-semibold"><AlertTriangle className="h-4 w-4" /> Event link unavailable</p>
            <p className="mt-1 text-xs">{error}</p>
            <Link href="/" className="mt-3 inline-block text-xs text-blue-300">Return to GRABPIC</Link>
          </div>
        ) : null}

        {event ? (
          <div className="mt-6 space-y-5">
            <section>
              <span className="inline-block rounded-full border border-emerald-500/30 bg-emerald-500/10 px-2.5 py-0.5 text-[11px] font-medium text-emerald-300">Verified event</span>
              <h1 className="mt-2 text-2xl font-semibold text-white">{event.name}</h1>
              {event.description ? <p className="mt-2 text-sm text-slate-300">{event.description}</p> : null}
              <div className="mt-3 flex flex-wrap gap-x-4 gap-y-2 text-xs text-slate-400">
                <span className="inline-flex items-center gap-1.5"><CalendarDays className="h-4 w-4 text-blue-400" />{formatDateTime(event.event_date)}</span>
                {event.location ? <span className="inline-flex items-center gap-1.5"><MapPin className="h-4 w-4 text-violet-400" />{event.location}</span> : null}
                <span>{event.photo_count} event photos</span>
              </div>
            </section>

            <form onSubmit={submitSearch} className="space-y-4">
              <section className="space-y-2 rounded-xl border border-slate-800 bg-[#070B14] p-4">
                <h2 className="flex items-center gap-2 text-sm font-semibold text-white"><ShieldCheck className="h-4 w-4 text-blue-400" /> Before you search</h2>
                <p className="text-xs leading-5 text-slate-300">{event.consent_notice.purpose}</p>
                <p className="text-xs leading-5 text-slate-400">{event.consent_notice.face_processing_explanation}</p>
                <p className="text-xs leading-5 text-slate-400">{event.consent_notice.embedding_explanation}</p>
                <p className="text-xs leading-5 text-slate-400">{event.consent_notice.retention_policy}</p>
                <p className="text-xs leading-5 text-slate-500">{event.consent_notice.score_disclaimer}</p>
                <label className="flex cursor-pointer items-start gap-2 border-t border-slate-800 pt-3 text-xs text-slate-200">
                  <input type="checkbox" checked={accepted} onChange={(e) => setAccepted(e.target.checked)} className="mt-0.5 accent-blue-500" />
                  <span>I have read this notice and agree to use my selfie to search photos for this event.</span>
                </label>
              </section>

              <label className="block space-y-2 text-xs font-medium text-slate-200">
                <span>Choose one clear selfie</span>
                <input type="file" accept="image/jpeg,image/png,image/webp" capture="user" onChange={(e) => setSelfie(e.target.files?.[0] ?? null)} className="block w-full rounded-lg border border-slate-700 bg-[#070B14] p-2 text-xs text-slate-300 file:mr-3 file:rounded-md file:border-0 file:bg-slate-800 file:px-3 file:py-2 file:text-xs file:text-slate-200" />
              </label>

              {error ? <p role="alert" className="rounded-lg border border-rose-500/30 bg-rose-500/10 p-3 text-xs text-rose-200">{error}</p> : null}
              <button type="submit" disabled={searching || loading || !event.phase2_ready} className="inline-flex w-full items-center justify-center gap-2 rounded-xl bg-gradient-to-r from-blue-600 to-violet-600 px-4 py-3 text-sm font-semibold text-white disabled:cursor-not-allowed disabled:opacity-50">
                <Search className="h-4 w-4" />{searching ? "Searching event photos…" : "Find my photos"}
              </button>
              {searching ? <p role="status" className="text-center text-xs text-slate-400">Your selfie is processed temporarily. This can take a short while.</p> : null}
            </form>

            {results ? (
              <section aria-live="polite" className="space-y-3 border-t border-slate-800 pt-5">
                <div>
                  <h2 className="text-base font-semibold text-white">Search results</h2>
                  {results.index_notice ? <p className="mt-1 text-xs text-amber-300">{results.index_notice}</p> : null}
                  {results.index_status === "indexing_in_progress" ? <p className="mt-1 text-xs text-slate-400">Some event photos are still being indexed; results may be incomplete.</p> : null}
                  <p className="mt-1 text-xs text-slate-500">{results.score_disclaimer}</p>
                </div>
                {results.results.length === 0 ? (
                  <div className="rounded-xl border border-slate-800 bg-[#070B14] p-5 text-center">
                    <p className="text-sm font-medium text-white">No matching photos found</p>
                    <p className="mt-1 text-xs text-slate-400">Try a clearer, well-lit selfie where your face is visible.</p>
                  </div>
                ) : (
                  <div className="grid gap-3 sm:grid-cols-2">
                    {results.results.map((match) => (
                      <article key={match.photo_id} className="overflow-hidden rounded-xl border border-slate-800 bg-[#070B14]">
                        <a href={match.download_url} target="_blank" rel="noreferrer">
                          {/* Short-lived signed URLs are authorized by the backend for this result set. */}
                          <Image src={match.thumbnail_url} alt="Photo matched from this event" width={640} height={360} unoptimized className="aspect-video w-full object-cover" />
                        </a>
                        <div className="flex items-center justify-between gap-2 p-3 text-xs">
                          <span className="text-slate-400">Similarity {match.match_score.toFixed(3)}</span>
                          <a href={match.download_url} download className="font-medium text-blue-300 hover:text-blue-200">Open original</a>
                        </div>
                      </article>
                    ))}
                  </div>
                )}
              </section>
            ) : null}
          </div>
        ) : null}
      </div>
    </main>
  );
}
