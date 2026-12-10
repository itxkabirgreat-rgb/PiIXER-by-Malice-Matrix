"use client";

import React, { useEffect, useState } from "react";
import Link from "next/link";
import { usePathname, useRouter } from "next/navigation";
import {
  Camera,
  LayoutDashboard,
  CalendarDays,
  HardDrive,
  UploadCloud,
  LogOut,
  Menu,
  X,
  Plus,
} from "lucide-react";
import { useAuth } from "@/hooks/useAuth";
import { useToast } from "@/components/ToastProvider";

const NAV_ITEMS = [
  { href: "/dashboard", label: "Dashboard", icon: LayoutDashboard },
  { href: "/events", label: "Events", icon: CalendarDays },
  { href: "/storage", label: "Storage", icon: HardDrive },
  { href: "/uploads", label: "Upload History", icon: UploadCloud },
];

export function AppShell({
  title,
  subtitle,
  actions,
  children,
}: {
  title: string;
  subtitle?: string;
  actions?: React.ReactNode;
  children: React.ReactNode;
}) {
  const { user, loading, logout } = useAuth();
  const router = useRouter();
  const pathname = usePathname();
  const { pushToast } = useToast();
  const [mobileMenuOpen, setMobileMenuOpen] = useState(false);

  useEffect(() => {
    if (!loading && !user) {
      const next = pathname ? `?next=${encodeURIComponent(pathname)}` : "";
      router.replace(`/login${next}`);
    }
  }, [loading, user, pathname, router]);

  async function handleLogout() {
    await logout();
    pushToast({ title: "Signed out", tone: "info" });
    router.replace("/login");
  }

  if (loading || !user) {
    return (
      <div className="flex min-h-screen items-center justify-center bg-[#070B14] px-4">
        <div className="w-full max-w-md space-y-4 rounded-2xl border border-slate-800/80 bg-[#0E1525] p-6">
          <div className="h-6 w-36 animate-pulse rounded-md bg-slate-800" />
          <div className="h-4 w-64 animate-pulse rounded-md bg-slate-800/70" />
          <div className="grid grid-cols-2 gap-3 pt-2">
            <div className="h-20 animate-pulse rounded-xl bg-slate-800/50" />
            <div className="h-20 animate-pulse rounded-xl bg-slate-800/50" />
          </div>
        </div>
      </div>
    );
  }

  return (
    <div className="min-h-screen bg-[#070B14] text-slate-100 lg:flex">
      {/* Mobile Header */}
      <header className="sticky top-0 z-30 flex items-center justify-between border-b border-slate-800/80 bg-[#0B1120]/95 px-4 py-3 backdrop-blur lg:hidden">
        <Link href="/dashboard" className="flex items-center gap-2.5">
          <span className="flex h-8 w-8 items-center justify-center rounded-lg bg-gradient-to-br from-blue-500 to-violet-600 text-white shadow">
            <Camera className="h-4 w-4" />
          </span>
          <span className="text-base font-semibold tracking-tight">GRABPIC</span>
        </Link>
        <button
          type="button"
          aria-label={mobileMenuOpen ? "Close menu" : "Open menu"}
          onClick={() => setMobileMenuOpen((v) => !v)}
          className="rounded-lg border border-slate-800 bg-slate-900/70 p-2 text-slate-300"
        >
          {mobileMenuOpen ? <X className="h-5 w-5" /> : <Menu className="h-5 w-5" />}
        </button>
      </header>

      {/* Sidebar */}
      <aside
        className={`${
          mobileMenuOpen ? "fixed inset-y-0 left-0 z-40 flex" : "hidden"
        } w-64 shrink-0 flex-col justify-between border-r border-slate-800/80 bg-[#0B1120] p-4 lg:sticky lg:top-0 lg:flex lg:h-screen`}
      >
        <div className="space-y-6">
          <div className="flex items-center justify-between px-2 pt-1">
            <Link href="/dashboard" className="flex items-center gap-2.5">
              <span className="flex h-9 w-9 items-center justify-center rounded-xl bg-gradient-to-br from-blue-500 to-violet-600 text-white shadow-lg shadow-blue-500/20">
                <Camera className="h-5 w-5" />
              </span>
              <div>
                <p className="text-base font-semibold tracking-tight text-white">GRABPIC</p>
                <p className="text-[11px] font-medium uppercase tracking-wider text-slate-400">
                  Phase 1 Console
                </p>
              </div>
            </Link>
          </div>

          <Link
            href="/events/new"
            onClick={() => setMobileMenuOpen(false)}
            className="flex items-center justify-center gap-2 rounded-xl bg-gradient-to-r from-blue-600 to-violet-600 px-3.5 py-2.5 text-sm font-medium text-white shadow-lg shadow-blue-600/20 transition hover:from-blue-500 hover:to-violet-500"
          >
            <Plus className="h-4 w-4" />
            New Event
          </Link>

          <nav aria-label="Organizer navigation" className="space-y-1">
            {NAV_ITEMS.map((item) => {
              const Icon = item.icon;
              const active =
                pathname === item.href || (item.href !== "/dashboard" && pathname.startsWith(item.href));
              return (
                <Link
                  key={item.href}
                  href={item.href}
                  onClick={() => setMobileMenuOpen(false)}
                  className={`flex items-center gap-3 rounded-xl px-3 py-2.5 text-sm font-medium transition ${
                    active
                      ? "border border-blue-500/30 bg-blue-500/10 text-blue-300"
                      : "text-slate-400 hover:bg-slate-800/50 hover:text-slate-100"
                  }`}
                >
                  <Icon className="h-4 w-4 shrink-0" />
                  {item.label}
                </Link>
              );
            })}
          </nav>
        </div>

        <div className="space-y-3 border-t border-slate-800/80 pt-4">
          <div className="rounded-xl border border-slate-800/80 bg-[#0E1525] px-3 py-2.5">
            <p className="truncate text-sm font-medium text-slate-100">{user.name}</p>
            <p className="truncate text-xs text-slate-400">{user.email}</p>
            <span className="mt-1.5 inline-block rounded-full border border-violet-500/30 bg-violet-500/10 px-2 py-0.5 text-[10px] font-semibold uppercase tracking-wide text-violet-300">
              {user.role}
            </span>
          </div>
          <button
            type="button"
            onClick={handleLogout}
            className="flex w-full items-center justify-center gap-2 rounded-xl border border-slate-800 bg-slate-900/60 px-3 py-2 text-sm font-medium text-slate-300 transition hover:border-rose-500/40 hover:bg-rose-500/10 hover:text-rose-200"
          >
            <LogOut className="h-4 w-4" />
            Sign Out
          </button>
        </div>
      </aside>

      {mobileMenuOpen ? (
        <div
          className="fixed inset-0 z-30 bg-black/60 lg:hidden"
          onClick={() => setMobileMenuOpen(false)}
        />
      ) : null}

      {/* Main Content */}
      <main className="min-w-0 flex-1 px-4 py-6 sm:px-6 lg:px-10 lg:py-8">
        <div className="mx-auto max-w-6xl space-y-6">
          <div className="flex flex-col gap-4 border-b border-slate-800/70 pb-5 sm:flex-row sm:items-center sm:justify-between">
            <div>
              <h1 className="text-2xl font-semibold tracking-tight text-white">{title}</h1>
              {subtitle ? <p className="mt-1 text-sm text-slate-400">{subtitle}</p> : null}
            </div>
            {actions ? <div className="flex flex-wrap items-center gap-2.5">{actions}</div> : null}
          </div>
          {children}
        </div>
      </main>
    </div>
  );
}
