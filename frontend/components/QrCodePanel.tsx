"use client";

import React, { useState } from "react";
import { Copy, Check, Download, RefreshCw, AlertTriangle, ExternalLink } from "lucide-react";
import { api, ApiClientError } from "@/lib/api";
import type { QRMetadata } from "@/types/api";
import { useToast } from "@/components/ToastProvider";
import { formatDateTime } from "@/lib/format";

export function QrCodePanel({
  eventId,
  initialQr,
  eventStatus,
  onUpdated,
}: {
  eventId: string;
  initialQr: QRMetadata | null;
  eventStatus: string;
  onUpdated?: (qr: QRMetadata) => void;
}) {
  const [qr, setQr] = useState<QRMetadata | null>(initialQr);
  const [copied, setCopied] = useState(false);
  const [rotating, setRotating] = useState(false);
  const [confirmRotate, setConfirmRotate] = useState(false);
  const [cacheBust, setCacheBust] = useState(() => Date.now());
  const { pushToast } = useToast();

  if (eventStatus === "inactive") {
    return (
      <div className="rounded-2xl border border-amber-500/30 bg-amber-500/10 p-6 text-sm text-amber-200">
        <div className="flex items-start gap-3">
          <AlertTriangle className="mt-0.5 h-5 w-5 shrink-0 text-amber-400" />
          <div>
            <p className="font-semibold">Event is currently inactive</p>
            <p className="mt-1 text-amber-200/80">
              QR codes and attendee public links are disabled while the event status is inactive.
              Activate the event in Settings to re-enable QR access.
            </p>
          </div>
        </div>
      </div>
    );
  }

  if (!qr) {
    return (
      <div className="rounded-2xl border border-slate-800 bg-[#0E1525] p-6 text-sm text-slate-400">
        QR metadata unavailable.
      </div>
    );
  }

  async function handleCopy() {
    if (!qr) return;
    try {
      await navigator.clipboard.writeText(qr.public_url);
      setCopied(true);
      pushToast({ title: "Attendee URL copied", tone: "success" });
      setTimeout(() => setCopied(false), 2000);
    } catch {
      pushToast({ title: "Unable to copy URL", tone: "error" });
    }
  }

  async function handleRegenerate(rotateToken: boolean) {
    setRotating(true);
    try {
      const updated = await api.regenerateEventQr(eventId, rotateToken);
      setQr(updated);
      setCacheBust(Date.now());
      setConfirmRotate(false);
      onUpdated?.(updated);
      pushToast({
        title: rotateToken ? "QR token rotated" : "QR code refreshed",
        description: rotateToken
          ? "Previous QR link was revoked and a new high-entropy link is active."
          : "QR image regenerated for the current PUBLIC_BASE_URL.",
        tone: "success",
      });
    } catch (err) {
      const msg = err instanceof ApiClientError ? err.message : "Failed to regenerate QR";
      pushToast({ title: "QR regeneration failed", description: msg, tone: "error" });
    } finally {
      setRotating(false);
    }
  }

  const previewUrl = `/api/events/${eventId}/qr?format=png&t=${cacheBust}`;

  return (
    <div className="rounded-2xl border border-slate-800/90 bg-[#0E1525] p-6">
      <div className="grid gap-6 md:grid-cols-[240px_1fr]">
        <div className="flex flex-col items-center justify-center rounded-2xl border border-slate-800 bg-white p-4 shadow-inner">
          {/* eslint-disable-next-line @next/next/no-img-element */}
          <img
            src={previewUrl}
            alt={`QR code for ${qr.public_slug}`}
            className="h-48 w-48 object-contain"
          />
        </div>

        <div className="flex flex-col justify-between space-y-4">
          <div className="space-y-3">
            <div>
              <p className="text-xs font-semibold uppercase tracking-wider text-blue-400">
                Dynamic Attendee Access Link
              </p>
              <div className="mt-2 flex flex-col gap-2 sm:flex-row sm:items-center">
                <input
                  readOnly
                  aria-label="Attendee public URL"
                  value={qr.public_url}
                  className="w-full rounded-xl border border-slate-800 bg-[#070B14] px-3.5 py-2 font-mono text-xs text-slate-200"
                />
                <div className="flex shrink-0 gap-2">
                  <button
                    type="button"
                    onClick={handleCopy}
                    className="inline-flex items-center gap-1.5 rounded-xl border border-slate-700 bg-slate-800/80 px-3 py-2 text-xs font-medium text-slate-100 transition hover:bg-slate-700"
                  >
                    {copied ? <Check className="h-3.5 w-3.5 text-emerald-400" /> : <Copy className="h-3.5 w-3.5" />}
                    {copied ? "Copied" : "Copy URL"}
                  </button>
                  <a
                    href={qr.public_url}
                    target="_blank"
                    rel="noreferrer"
                    className="inline-flex items-center gap-1 rounded-xl border border-slate-700 bg-slate-800/80 px-3 py-2 text-xs font-medium text-slate-200 transition hover:bg-slate-700"
                  >
                    <ExternalLink className="h-3.5 w-3.5" />
                    Test
                  </a>
                </div>
              </div>
            </div>

            {qr.is_localhost_url ? (
              <div className="flex items-start gap-2 rounded-xl border border-amber-500/30 bg-amber-500/10 px-3 py-2 text-xs text-amber-200">
                <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0 text-amber-400" />
                <span>
                  Base URL is currently <code className="font-mono">{qr.base_url}</code>. Update{" "}
                  <code className="font-mono">PUBLIC_BASE_URL</code> before printing QR codes for
                  external attendee phones.
                </span>
              </div>
            ) : null}

            <div className="grid grid-cols-2 gap-3 text-xs text-slate-400">
              <div>
                <span className="block text-slate-500">Event Slug</span>
                <span className="font-mono text-slate-200">{qr.public_slug}</span>
              </div>
              <div>
                <span className="block text-slate-500">Active Token Issued</span>
                <span className="text-slate-200">{formatDateTime(qr.token_created_at)}</span>
              </div>
            </div>
          </div>

          <div className="flex flex-wrap items-center gap-2.5 border-t border-slate-800 pt-4">
            <a
              href={qr.png_download_path}
              download
              className="inline-flex items-center gap-1.5 rounded-xl bg-blue-600 px-3.5 py-2 text-xs font-medium text-white transition hover:bg-blue-500"
            >
              <Download className="h-3.5 w-3.5" />
              Download PNG
            </a>
            <a
              href={qr.svg_download_path}
              download
              className="inline-flex items-center gap-1.5 rounded-xl border border-slate-700 bg-slate-800/90 px-3.5 py-2 text-xs font-medium text-slate-100 transition hover:bg-slate-700"
            >
              <Download className="h-3.5 w-3.5" />
              Download SVG
            </a>

            {!confirmRotate ? (
              <button
                type="button"
                disabled={rotating}
                onClick={() => setConfirmRotate(true)}
                className="inline-flex items-center gap-1.5 rounded-xl border border-violet-500/40 bg-violet-500/10 px-3.5 py-2 text-xs font-medium text-violet-200 transition hover:bg-violet-500/20"
              >
                <RefreshCw className="h-3.5 w-3.5" />
                Rotate QR Token
              </button>
            ) : (
              <div className="flex items-center gap-2 rounded-xl border border-rose-500/40 bg-rose-500/10 px-3 py-1.5 text-xs">
                <span className="text-rose-200">Revoke old QR link?</span>
                <button
                  type="button"
                  disabled={rotating}
                  onClick={() => handleRegenerate(true)}
                  className="rounded-lg bg-rose-600 px-2.5 py-1 font-medium text-white hover:bg-rose-500"
                >
                  {rotating ? "Rotating..." : "Confirm Rotate"}
                </button>
                <button
                  type="button"
                  onClick={() => setConfirmRotate(false)}
                  className="rounded-lg px-2 py-1 text-slate-300 hover:text-white"
                >
                  Cancel
                </button>
              </div>
            )}
          </div>
        </div>
      </div>
    </div>
  );
}
