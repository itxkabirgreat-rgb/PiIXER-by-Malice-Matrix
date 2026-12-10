"use client";

import React, { useEffect, useState } from "react";
import Link from "next/link";
import { useParams, useRouter } from "next/navigation";
import { useForm } from "react-hook-form";
import { zodResolver } from "@hookform/resolvers/zod";
import { ArrowLeft, AlertTriangle, Trash2 } from "lucide-react";
import { AppShell } from "@/components/AppShell";
import { StorageSelectorCards } from "@/components/StorageSelectorCards";
import { updateEventSchema, type UpdateEventFormValues } from "@/lib/validators";
import { toDatetimeLocalValue } from "@/lib/format";
import { api, ApiClientError } from "@/lib/api";
import type { EventItem, StorageProvider, StorageProviderInfo } from "@/types/api";
import { useToast } from "@/components/ToastProvider";

export default function EventSettingsPage() {
  const params = useParams<{ id: string }>();
  const eventId = params.id;
  const router = useRouter();
  const { pushToast } = useToast();

  const [event, setEvent] = useState<EventItem | null>(null);
  const [providers, setProviders] = useState<StorageProviderInfo[]>([]);
  const [loading, setLoading] = useState(true);
  const [serverError, setServerError] = useState<string | null>(null);
  const [confirmDelete, setConfirmDelete] = useState(false);
  const [deleting, setDeleting] = useState(false);

  const {
    register,
    handleSubmit,
    reset,
    setValue,
    watch,
    formState: { errors, isSubmitting },
  } = useForm<UpdateEventFormValues>({
    resolver: zodResolver(updateEventSchema),
  });

  const selectedProvider = watch("storage_provider") || "local";

  useEffect(() => {
    let active = true;
    async function load() {
      try {
        const [ev, provRes] = await Promise.all([
          api.getEvent(eventId),
          api.getStorageProviders(),
        ]);
        if (!active) return;
        setEvent(ev);
        setProviders(provRes.providers);
        reset({
          name: ev.name,
          description: ev.description || "",
          event_date: toDatetimeLocalValue(ev.event_date),
          location: ev.location || "",
          status: ev.status === "inactive" ? "inactive" : ev.status === "draft" ? "draft" : "active",
          storage_provider: ev.storage_provider,
        });
      } catch (err) {
        if (active) {
          setServerError(err instanceof ApiClientError ? err.message : "Unable to load settings");
        }
      } finally {
        if (active) setLoading(false);
      }
    }
    void load();
    return () => {
      active = false;
    };
  }, [eventId, reset]);

  async function onSubmit(values: UpdateEventFormValues) {
    if (!event) return;
    setServerError(null);
    try {
      const payload: Parameters<typeof api.updateEvent>[1] = {
        name: values.name,
        description: values.description || null,
        event_date: new Date(values.event_date).toISOString(),
        location: values.location || null,
        status: values.status,
      };
      if (!event.storage_locked && values.storage_provider) {
        payload.storage_provider = values.storage_provider;
      }
      const updated = await api.updateEvent(event.id, payload);
      setEvent(updated);
      pushToast({ title: "Event settings saved", tone: "success" });
    } catch (err) {
      const msg = err instanceof ApiClientError ? err.message : "Failed to update event";
      setServerError(msg);
      pushToast({ title: "Update failed", description: msg, tone: "error" });
    }
  }

  async function handleDeleteEvent() {
    if (!event) return;
    setDeleting(true);
    try {
      const res = await api.deleteEvent(event.id);
      pushToast({ title: "Event deleted", description: res.message, tone: "success" });
      router.push("/events");
    } catch (err) {
      const msg = err instanceof ApiClientError ? err.message : "Deletion failed";
      setServerError(msg);
      pushToast({ title: "Event deletion paused", description: msg, tone: "error" });
    } finally {
      setDeleting(false);
    }
  }

  return (
    <AppShell
      title={event ? `Settings — ${event.name}` : "Event Settings"}
      subtitle="Modify event metadata, toggle public QR availability, or safely delete event data."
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
      {loading || !event ? (
        <div className="h-64 animate-pulse rounded-2xl border border-slate-800 bg-[#0E1525]" />
      ) : (
        <div className="space-y-6">
          {serverError ? (
            <div
              role="alert"
              className="flex items-start gap-2.5 rounded-xl border border-rose-500/40 bg-rose-500/10 p-4 text-sm text-rose-200"
            >
              <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0 text-rose-400" />
              <span>{serverError}</span>
            </div>
          ) : null}

          <form onSubmit={handleSubmit(onSubmit)} noValidate className="space-y-6">
            <div className="rounded-2xl border border-slate-800/90 bg-[#0E1525] p-6 space-y-4">
              <h2 className="text-base font-semibold text-white">Event Configuration</h2>
              <div className="grid gap-4 md:grid-cols-2">
                <div className="md:col-span-2">
                  <label htmlFor="set-name" className="block text-xs font-medium text-slate-300">
                    Event Name
                  </label>
                  <input
                    id="set-name"
                    type="text"
                    {...register("name")}
                    className="mt-1.5 w-full rounded-xl border border-slate-700 bg-[#070B14] px-3.5 py-2.5 text-sm text-white outline-none focus:border-blue-500"
                  />
                  {errors.name ? (
                    <p className="mt-1 text-xs text-rose-400">{errors.name.message}</p>
                  ) : null}
                </div>

                <div>
                  <label htmlFor="set-date" className="block text-xs font-medium text-slate-300">
                    Event Date & Time
                  </label>
                  <input
                    id="set-date"
                    type="datetime-local"
                    {...register("event_date")}
                    className="mt-1.5 w-full rounded-xl border border-slate-700 bg-[#070B14] px-3.5 py-2.5 text-sm text-white outline-none focus:border-blue-500"
                  />
                </div>

                <div>
                  <label htmlFor="set-location" className="block text-xs font-medium text-slate-300">
                    Location
                  </label>
                  <input
                    id="set-location"
                    type="text"
                    {...register("location")}
                    className="mt-1.5 w-full rounded-xl border border-slate-700 bg-[#070B14] px-3.5 py-2.5 text-sm text-white outline-none focus:border-blue-500"
                  />
                </div>

                <div>
                  <label htmlFor="set-status" className="block text-xs font-medium text-slate-300">
                    Event Status
                  </label>
                  <select
                    id="set-status"
                    {...register("status")}
                    className="mt-1.5 w-full rounded-xl border border-slate-700 bg-[#070B14] px-3.5 py-2.5 text-sm text-white outline-none focus:border-blue-500"
                  >
                    <option value="active">Active (QR enabled)</option>
                    <option value="draft">Draft</option>
                    <option value="inactive">Inactive (QR rejected)</option>
                  </select>
                </div>

                <div className="md:col-span-2">
                  <label htmlFor="set-desc" className="block text-xs font-medium text-slate-300">
                    Description
                  </label>
                  <textarea
                    id="set-desc"
                    rows={3}
                    {...register("description")}
                    className="mt-1.5 w-full rounded-xl border border-slate-700 bg-[#070B14] px-3.5 py-2.5 text-sm text-white outline-none focus:border-blue-500"
                  />
                </div>
              </div>
            </div>

            <div className="rounded-2xl border border-slate-800/90 bg-[#0E1525] p-6 space-y-4">
              <h2 className="text-base font-semibold text-white">Storage Backend</h2>
              <StorageSelectorCards
                providers={providers}
                value={selectedProvider as StorageProvider}
                locked={event.storage_locked || event.photo_count > 0}
                onChange={(prov) => setValue("storage_provider", prov)}
              />
            </div>

            <div className="flex justify-end">
              <button
                type="submit"
                disabled={isSubmitting}
                className="rounded-xl bg-gradient-to-r from-blue-600 to-violet-600 px-5 py-2.5 text-sm font-semibold text-white shadow hover:from-blue-500 hover:to-violet-500 disabled:opacity-60"
              >
                {isSubmitting ? "Saving..." : "Save Changes"}
              </button>
            </div>
          </form>

          <div className="rounded-2xl border border-rose-500/30 bg-[#180E16] p-6 space-y-3">
            <h2 className="text-base font-semibold text-rose-200">Danger Zone</h2>
            <p className="text-xs text-rose-200/80">
              Deleting an event removes all stored original photographs and thumbnails from{" "}
              <code className="font-mono">{event.storage_provider}</code> before deleting database
              metadata. If storage deletion fails, the event remains marked for safe retry.
            </p>
            {!confirmDelete ? (
              <button
                type="button"
                onClick={() => setConfirmDelete(true)}
                className="inline-flex items-center gap-1.5 rounded-xl border border-rose-500/50 bg-rose-600/20 px-4 py-2 text-xs font-semibold text-rose-200 hover:bg-rose-600/30"
              >
                <Trash2 className="h-3.5 w-3.5" />
                Delete Event
              </button>
            ) : (
              <div className="flex flex-wrap items-center gap-3 pt-1">
                <button
                  type="button"
                  disabled={deleting}
                  onClick={() => void handleDeleteEvent()}
                  className="rounded-xl bg-rose-600 px-4 py-2 text-xs font-semibold text-white hover:bg-rose-500"
                >
                  {deleting ? "Deleting objects..." : "Yes, Delete Event & All Photos"}
                </button>
                <button
                  type="button"
                  onClick={() => setConfirmDelete(false)}
                  className="rounded-xl border border-slate-700 px-4 py-2 text-xs text-slate-300 hover:text-white"
                >
                  Cancel
                </button>
              </div>
            )}
          </div>
        </div>
      )}
    </AppShell>
  );
}
