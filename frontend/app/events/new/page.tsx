"use client";

import React, { useEffect, useState } from "react";
import { useRouter } from "next/navigation";
import { useForm } from "react-hook-form";
import { zodResolver } from "@hookform/resolvers/zod";
import { AlertTriangle } from "lucide-react";
import { AppShell } from "@/components/AppShell";
import { StorageSelectorCards } from "@/components/StorageSelectorCards";
import { createEventSchema, type CreateEventFormValues } from "@/lib/validators";
import { api, ApiClientError } from "@/lib/api";
import type { StorageProvider, StorageProviderInfo } from "@/types/api";
import { useToast } from "@/components/ToastProvider";

export default function CreateEventPage() {
  const router = useRouter();
  const { pushToast } = useToast();
  const [providers, setProviders] = useState<StorageProviderInfo[]>([]);
  const [loadingProviders, setLoadingProviders] = useState(true);
  const [serverError, setServerError] = useState<string | null>(null);

  const {
    register,
    handleSubmit,
    setValue,
    watch,
    formState: { errors, isSubmitting },
  } = useForm<CreateEventFormValues>({
    resolver: zodResolver(createEventSchema),
    defaultValues: {
      name: "",
      description: "",
      event_date: new Date(Date.now() + 86400_000).toISOString().slice(0, 16),
      location: "",
      storage_provider: "local",
      status: "active",
    },
  });

  const selectedProvider = watch("storage_provider");

  useEffect(() => {
    let active = true;
    api
      .getStorageProviders()
      .then((res) => {
        if (active) setProviders(res.providers);
      })
      .catch(() => {
        if (active) setServerError("Unable to query storage provider availability");
      })
      .finally(() => {
        if (active) setLoadingProviders(false);
      });
    return () => {
      active = false;
    };
  }, []);

  async function onSubmit(values: CreateEventFormValues) {
    setServerError(null);
    try {
      const isoDate = new Date(values.event_date).toISOString();
      const created = await api.createEvent({
        name: values.name,
        description: values.description || null,
        event_date: isoDate,
        location: values.location || null,
        storage_provider: values.storage_provider,
        status: values.status,
      });
      pushToast({
        title: "Event created",
        description: `QR token issued using ${created.storage_provider.toUpperCase()} storage.`,
        tone: "success",
      });
      router.push(`/events/${created.id}`);
    } catch (err) {
      const msg = err instanceof ApiClientError ? err.message : "Failed to create event";
      setServerError(msg);
    }
  }

  return (
    <AppShell
      title="Create Event"
      subtitle="Configure event details and select the dedicated photo storage backend."
    >
      <form onSubmit={handleSubmit(onSubmit)} noValidate className="space-y-6">
        {serverError ? (
          <div
            role="alert"
            className="flex items-start gap-2.5 rounded-xl border border-rose-500/40 bg-rose-500/10 p-4 text-sm text-rose-200"
          >
            <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0 text-rose-400" />
            <span>{serverError}</span>
          </div>
        ) : null}

        <div className="rounded-2xl border border-slate-800/90 bg-[#0E1525] p-6 space-y-5">
          <h2 className="text-base font-semibold text-white">Event Details</h2>

          <div className="grid gap-4 md:grid-cols-2">
            <div className="md:col-span-2">
              <label htmlFor="ev-name" className="block text-xs font-medium text-slate-300">
                Event Name
              </label>
              <input
                id="ev-name"
                type="text"
                {...register("name")}
                placeholder="Annual University Convocation 2026"
                className="mt-1.5 w-full rounded-xl border border-slate-700 bg-[#070B14] px-3.5 py-2.5 text-sm text-white outline-none focus:border-blue-500"
              />
              {errors.name ? (
                <p className="mt-1 text-xs text-rose-400">{errors.name.message}</p>
              ) : null}
            </div>

            <div>
              <label htmlFor="ev-date" className="block text-xs font-medium text-slate-300">
                Event Date & Time
              </label>
              <input
                id="ev-date"
                type="datetime-local"
                {...register("event_date")}
                className="mt-1.5 w-full rounded-xl border border-slate-700 bg-[#070B14] px-3.5 py-2.5 text-sm text-white outline-none focus:border-blue-500"
              />
              {errors.event_date ? (
                <p className="mt-1 text-xs text-rose-400">{errors.event_date.message}</p>
              ) : null}
            </div>

            <div>
              <label htmlFor="ev-location" className="block text-xs font-medium text-slate-300">
                Location (optional)
              </label>
              <input
                id="ev-location"
                type="text"
                {...register("location")}
                placeholder="Main Auditorium, North Campus"
                className="mt-1.5 w-full rounded-xl border border-slate-700 bg-[#070B14] px-3.5 py-2.5 text-sm text-white outline-none focus:border-blue-500"
              />
            </div>

            <div>
              <label htmlFor="ev-status" className="block text-xs font-medium text-slate-300">
                Initial Status
              </label>
              <select
                id="ev-status"
                {...register("status")}
                className="mt-1.5 w-full rounded-xl border border-slate-700 bg-[#070B14] px-3.5 py-2.5 text-sm text-white outline-none focus:border-blue-500"
              >
                <option value="active">Active (QR enabled)</option>
                <option value="draft">Draft</option>
                <option value="inactive">Inactive</option>
              </select>
            </div>

            <div className="md:col-span-2">
              <label htmlFor="ev-desc" className="block text-xs font-medium text-slate-300">
                Description (optional)
              </label>
              <textarea
                id="ev-desc"
                rows={3}
                {...register("description")}
                placeholder="Notes for event photographers and attendees..."
                className="mt-1.5 w-full rounded-xl border border-slate-700 bg-[#070B14] px-3.5 py-2.5 text-sm text-white outline-none focus:border-blue-500"
              />
            </div>
          </div>
        </div>

        <div className="rounded-2xl border border-slate-800/90 bg-[#0E1525] p-6 space-y-4">
          <div>
            <h2 className="text-base font-semibold text-white">Photo Storage Destination</h2>
            <p className="mt-1 text-xs text-slate-400">
              Select where photographs for this event will be stored. Selection locks automatically
              once the first photo is uploaded.
            </p>
          </div>
          <StorageSelectorCards
            providers={providers}
            loading={loadingProviders}
            value={selectedProvider}
            onChange={(prov: StorageProvider) => setValue("storage_provider", prov)}
          />
        </div>

        <div className="flex justify-end gap-3">
          <button
            type="button"
            onClick={() => router.back()}
            className="rounded-xl border border-slate-700 px-4 py-2.5 text-sm font-medium text-slate-300 hover:bg-slate-800"
          >
            Cancel
          </button>
          <button
            type="submit"
            disabled={isSubmitting}
            className="rounded-xl bg-gradient-to-r from-blue-600 to-violet-600 px-5 py-2.5 text-sm font-semibold text-white shadow-lg shadow-blue-600/20 hover:from-blue-500 hover:to-violet-500 disabled:opacity-60"
          >
            {isSubmitting ? "Creating Event..." : "Create Event & Generate QR"}
          </button>
        </div>
      </form>
    </AppShell>
  );
}
