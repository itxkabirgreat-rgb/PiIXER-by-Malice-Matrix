"use client";

import React, { useCallback, useEffect, useState } from "react";
import { RefreshCw, CheckCircle2, AlertTriangle, ShieldAlert } from "lucide-react";
import { AppShell } from "@/components/AppShell";
import { StorageSelectorCards } from "@/components/StorageSelectorCards";
import { api, ApiClientError } from "@/lib/api";
import { formatBytes } from "@/lib/format";
import type { StorageProvider, StorageProviderInfo, StorageUsageResponse } from "@/types/api";
import { useToast } from "@/components/ToastProvider";

export default function StorageManagementPage() {
  const [providers, setProviders] = useState<StorageProviderInfo[]>([]);
  const [usage, setUsage] = useState<StorageUsageResponse | null>(null);
  const [selected, setSelected] = useState<StorageProvider>("local");
  const [loading, setLoading] = useState(true);
  const [validating, setValidating] = useState<StorageProvider | null>(null);
  const { pushToast } = useToast();

  const loadAll = useCallback(async () => {
    setLoading(true);
    try {
      const [provRes, usageRes] = await Promise.all([
        api.getStorageProviders(),
        api.getStorageUsage(),
      ]);
      setProviders(provRes.providers);
      setUsage(usageRes);
    } catch (err) {
      pushToast({
        title: "Failed to load storage metrics",
        description: err instanceof ApiClientError ? err.message : undefined,
        tone: "error",
      });
    } finally {
      setLoading(false);
    }
  }, [pushToast]);

  useEffect(() => {
    void loadAll();
  }, [loadAll]);

  async function handleValidate(provider: StorageProvider) {
    setValidating(provider);
    try {
      const res = await api.validateStorageProvider(provider);
      pushToast({
        title: `${provider.toUpperCase()} validation ${res.valid ? "passed" : "failed"}`,
        description: res.message,
        tone: res.valid ? "success" : "error",
      });
      await loadAll();
    } catch (err) {
      pushToast({
        title: "Validation failed",
        description: err instanceof ApiClientError ? err.message : undefined,
        tone: "error",
      });
    } finally {
      setValidating(null);
    }
  }

  return (
    <AppShell
      title="Storage Management"
      subtitle="Inspect local filesystem and S3-compatible/Cloudflare R2 health, usage, and cost thresholds."
      actions={
        <button
          type="button"
          onClick={() => void loadAll()}
          className="inline-flex items-center gap-1.5 rounded-xl border border-slate-700 bg-[#0E1525] px-3.5 py-2 text-xs font-medium text-slate-200 hover:bg-slate-800"
        >
          <RefreshCw className="h-3.5 w-3.5" />
          Refresh
        </button>
      }
    >
      <div className="space-y-6">
        <StorageSelectorCards
          providers={providers}
          value={selected}
          onChange={setSelected}
          loading={loading}
        />

        <div className="grid gap-4 md:grid-cols-2">
          {(usage?.providers || []).map((p) => (
            <div
              key={p.provider}
              className="rounded-2xl border border-slate-800/90 bg-[#0E1525] p-6 space-y-4"
            >
              <div className="flex items-center justify-between">
                <h2 className="text-base font-semibold text-white">
                  {p.provider === "local" ? "Local Server Usage" : "Cloud Bucket Usage"}
                </h2>
                <button
                  type="button"
                  disabled={validating === p.provider}
                  onClick={() => void handleValidate(p.provider)}
                  className="rounded-xl border border-slate-700 bg-slate-900 px-3 py-1.5 text-xs font-medium text-slate-200 hover:bg-slate-800"
                >
                  {validating === p.provider ? "Testing..." : "Test Connection"}
                </button>
              </div>

              <div className="grid grid-cols-2 gap-4 text-xs">
                <div className="rounded-xl border border-slate-800 bg-[#070B14] p-3">
                  <span className="block text-slate-500">Live Stored Objects</span>
                  <span className="mt-1 block text-lg font-semibold text-white">
                    {p.object_count}
                  </span>
                </div>
                <div className="rounded-xl border border-slate-800 bg-[#070B14] p-3">
                  <span className="block text-slate-500">Live Bytes Used</span>
                  <span className="mt-1 block text-lg font-semibold text-white">
                    {formatBytes(p.total_bytes)}
                  </span>
                </div>
                <div className="rounded-xl border border-slate-800 bg-[#070B14] p-3">
                  <span className="block text-slate-500">DB Photo Records</span>
                  <span className="mt-1 block text-base font-semibold text-slate-200">
                    {p.database_photo_count}
                  </span>
                </div>
                <div className="rounded-xl border border-slate-800 bg-[#070B14] p-3">
                  <span className="block text-slate-500">DB Photo Bytes</span>
                  <span className="mt-1 block text-base font-semibold text-slate-200">
                    {formatBytes(p.database_photo_bytes)}
                  </span>
                </div>
              </div>

              {p.provider === "s3" ? (
                <div
                  className={`flex items-start gap-2.5 rounded-xl border p-3 text-xs ${
                    p.threshold_exceeded
                      ? "border-rose-500/40 bg-rose-500/10 text-rose-200"
                      : "border-amber-500/30 bg-amber-500/10 text-amber-200"
                  }`}
                >
                  {p.threshold_exceeded ? (
                    <ShieldAlert className="mt-0.5 h-4 w-4 shrink-0 text-rose-400" />
                  ) : (
                    <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0 text-amber-400" />
                  )}
                  <div className="space-y-1">
                    <p>{p.cost_warning}</p>
                    {p.estimated_monthly_cost_usd !== null ? (
                      <p className="font-mono text-[11px]">
                        Estimated monthly storage: ${p.estimated_monthly_cost_usd.toFixed(4)} USD
                        {p.warn_threshold_bytes
                          ? ` · Warning threshold: ${formatBytes(p.warn_threshold_bytes)}`
                          : ""}
                      </p>
                    ) : null}
                  </div>
                </div>
              ) : (
                <div className="flex items-start gap-2 rounded-xl border border-emerald-500/20 bg-emerald-500/5 p-3 text-xs text-emerald-200/90">
                  <CheckCircle2 className="mt-0.5 h-4 w-4 shrink-0 text-emerald-400" />
                  <span>
                    Local storage requires zero cloud account or paid subscription. Ensure the
                    configured Docker volume or host drive has adequate capacity.
                  </span>
                </div>
              )}
            </div>
          ))}
        </div>
      </div>
    </AppShell>
  );
}
