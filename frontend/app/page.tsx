import Link from "next/link";
import { Camera, QrCode, HardDrive, UploadCloud, ShieldCheck, ArrowRight } from "lucide-react";

const CAPABILITIES = [
  {
    icon: HardDrive,
    title: "Per-Event Dual Storage",
    body: "Choose Local Server Storage or Private S3 / Cloudflare R2 buckets independently per event without hardcoding a single destination.",
  },
  {
    icon: QrCode,
    title: "Dynamic High-Entropy QR",
    body: "Generate unique, revocable event QR links in PNG and SVG formats that adapt to PUBLIC_BASE_URL and rotate cleanly on demand.",
  },
  {
    icon: UploadCloud,
    title: "Verified Bulk Ingestion",
    body: "Multi-file drag & drop with Pillow verification, decompression bomb guards, SHA-256 deduplication, and automatic WebP thumbnails.",
  },
  {
    icon: ShieldCheck,
    title: "Organizer Isolation",
    body: "Argon2id passwords, HttpOnly cookie sessions, CSRF protection, and strict per-organizer ownership checks across APIs and objects.",
  },
];

export default function LandingPage() {
  return (
    <div className="min-h-screen bg-[#070B14] text-slate-100">
      <header className="border-b border-slate-800/80 bg-[#070B14]/90 backdrop-blur">
        <div className="mx-auto flex max-w-6xl items-center justify-between px-4 py-4 sm:px-6">
          <Link href="/" className="flex items-center gap-2.5">
            <span className="flex h-9 w-9 items-center justify-center rounded-xl bg-gradient-to-br from-blue-500 to-violet-600 text-white shadow-lg shadow-blue-500/20">
              <Camera className="h-5 w-5" />
            </span>
            <span className="text-lg font-semibold tracking-tight text-white">GRABPIC</span>
          </Link>

          <div className="flex items-center gap-3">
            <Link
              href="/login"
              className="rounded-xl px-3.5 py-2 text-sm font-medium text-slate-300 transition hover:bg-slate-800/60 hover:text-white"
            >
              Sign In
            </Link>
            <Link
              href="/register"
              className="rounded-xl bg-gradient-to-r from-blue-600 to-violet-600 px-4 py-2 text-sm font-medium text-white shadow-lg shadow-blue-600/20 transition hover:from-blue-500 hover:to-violet-500"
            >
              Get Started
            </Link>
          </div>
        </div>
      </header>

      <main className="mx-auto max-w-6xl px-4 py-16 sm:px-6 lg:py-24">
        <div className="max-w-3xl space-y-6">
          <div className="inline-flex items-center gap-2 rounded-full border border-blue-500/30 bg-blue-500/10 px-3.5 py-1 text-xs font-medium text-blue-300">
            Phase 1 Foundation · Event Storage, QR & Bulk Ingestion
          </div>
          <h1 className="text-4xl font-semibold tracking-tight text-white sm:text-5xl">
            Organize thousands of university event photos with zero storage lock-in.
          </h1>
          <p className="text-base leading-relaxed text-slate-300 sm:text-lg">
            GRABPIC gives event organizers a unified workspace to create events, route photos to
            local server storage or private S3/R2 buckets, distribute revocable QR codes, and
            prepare clean image pipelines for Phase 2 AI face retrieval.
          </p>
          <div className="flex flex-wrap items-center gap-3 pt-2">
            <Link
              href="/register"
              className="inline-flex items-center gap-2 rounded-xl bg-gradient-to-r from-blue-600 to-violet-600 px-5 py-3 text-sm font-semibold text-white shadow-lg shadow-blue-600/25 transition hover:from-blue-500 hover:to-violet-500"
            >
              Create Organizer Account
              <ArrowRight className="h-4 w-4" />
            </Link>
            <Link
              href="/dashboard"
              className="inline-flex items-center gap-2 rounded-xl border border-slate-700 bg-[#0E1525] px-5 py-3 text-sm font-medium text-slate-200 transition hover:border-slate-500 hover:text-white"
            >
              Open Console
            </Link>
          </div>
        </div>

        <section className="mt-16 grid gap-5 sm:grid-cols-2">
          {CAPABILITIES.map((cap) => {
            const Icon = cap.icon;
            return (
              <div
                key={cap.title}
                className="rounded-2xl border border-slate-800/90 bg-[#0E1525] p-6 transition hover:border-slate-700"
              >
                <div className="flex h-10 w-10 items-center justify-center rounded-xl bg-blue-500/15 text-blue-400">
                  <Icon className="h-5 w-5" />
                </div>
                <h2 className="mt-4 text-lg font-semibold text-white">{cap.title}</h2>
                <p className="mt-2 text-sm leading-relaxed text-slate-400">{cap.body}</p>
              </div>
            );
          })}
        </section>
      </main>
    </div>
  );
}
