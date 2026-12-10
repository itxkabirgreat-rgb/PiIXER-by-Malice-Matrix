"use client";

import React from "react";
import { HardDrive, Cloud, CheckCircle2, AlertTriangle, Lock } from "lucide-react";
import type { StorageProvider, StorageProviderInfo } from "@/types/api";

interface StorageSelectorCardsProps {
  providers: StorageProviderInfo[];
  value: StorageProvider;
  onChange?: (provider: StorageProvider) => void;
  locked?: boolean;
  loading?: boolean;
}

export function StorageSelectorCards({
  providers,
  value,
  onChange,
  locked = false,
  loading = false,
}: StorageSelectorCardsProps) {
  if (loading) {
    return (
      <div className="grid gap-4 md:grid-cols-2">
        <div className="h-44 animate-pulse rounded-2xl border border-slate-800 bg-[#0E1525]" />
        <div className="h-44 animate-pulse rounded-2xl border border-slate-800 bg-[#0E1525]" />
      </div>
    );
  }

  return (
    <div className="space-y-3">
      {locked ? (
        <div className="flex items-center gap-2 rounded-xl border border-amber-500/30 bg-amber-500/10 px-3.5 py-2.5 text-xs text-amber-200">
          <Lock className="h-4 w-4 shrink-0 text-amber-400" />
          <span>
            Storage provider is locked because this event already contains uploaded photographs.
          </span>
        </div>
      ) : null}

      <div className="grid gap-4 md:grid-cols-2" role="radiogroup" aria-label="Storage provider">
        {providers.map((prov) => {
          const isLocal = prov.provider === "local";
          const Icon = isLocal ? HardDrive : Cloud;
          const isSelected = value === prov.provider;
          const isSelectable = !locked && prov.configured && prov.healthy;

          return (
            <button
              key={prov.provider}
              type="button"
              role="radio"
              aria-checked={isSelected}
              aria-disabled={!isSelectable && !isSelected}
              disabled={locked || (!prov.configured && !isSelected) || (!prov.healthy && !isSelected)}
              onClick={() => {
                if (isSelectable && onChange) {
                  onChange(prov.provider);
                }
              }}
              className={`group flex flex-col justify-between rounded-2xl border p-5 text-left transition ${
                isSelected
                  ? "border-blue-500 bg-blue-500/10 shadow-lg shadow-blue-500/10"
                  : isSelectable
                    ? "border-slate-800 bg-[#0E1525] hover:border-slate-600"
                    : "cursor-not-allowed border-slate-800/70 bg-[#0B101D] opacity-75"
              }`}
            >
              <div className="space-y-3">
                <div className="flex items-start justify-between gap-3">
                  <div className="flex items-center gap-2.5">
                    <span
                      className={`flex h-10 w-10 items-center justify-center rounded-xl ${
                        isSelected
                          ? "bg-blue-500/20 text-blue-300"
                          : "bg-slate-800/80 text-slate-300"
                      }`}
                    >
                      <Icon className="h-5 w-5" />
                    </span>
                    <div>
                      <p className="text-sm font-semibold tracking-wide text-white">
                        {prov.display_name}
                      </p>
                      <p className="text-xs text-slate-400">{prov.destination_summary}</p>
                    </div>
                  </div>

                  {prov.healthy && prov.configured ? (
                    <span className="inline-flex items-center gap-1 rounded-full border border-emerald-500/30 bg-emerald-500/10 px-2.5 py-0.5 text-[11px] font-medium text-emerald-300">
                      <CheckCircle2 className="h-3.5 w-3.5" />
                      Available
                    </span>
                  ) : (
                    <span className="inline-flex items-center gap-1 rounded-full border border-rose-500/30 bg-rose-500/10 px-2.5 py-0.5 text-[11px] font-medium text-rose-300">
                      <AlertTriangle className="h-3.5 w-3.5" />
                      Unavailable
                    </span>
                  )}
                </div>

                <p className="text-sm text-slate-300">{prov.description}</p>
              </div>

              <div className="mt-4 space-y-1.5 border-t border-slate-800/80 pt-3 text-xs">
                {isLocal ? (
                  <p className="text-slate-400">
                    Note: Local storage writes to the server/computer running the GRABPIC backend,
                    not the visitor&apos;s browser device.
                  </p>
                ) : (
                  <p className="text-slate-400">
                    Private bucket access with short-lived presigned URLs. Usage beyond free
                    provider quotas may incur storage charges.
                  </p>
                )}

                {prov.missing_config.length > 0 ? (
                  <p className="font-mono text-[11px] text-rose-300">
                    Missing config: {prov.missing_config.join(", ")}
                  </p>
                ) : prov.error_message ? (
                  <p className="text-[11px] text-rose-300">{prov.error_message}</p>
                ) : null}
              </div>
            </button>
          );
        })}
      </div>
    </div>
  );
}
