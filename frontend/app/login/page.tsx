"use client";

import React, { Suspense, useState } from "react";
import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import { useForm } from "react-hook-form";
import { zodResolver } from "@hookform/resolvers/zod";
import { Camera, AlertTriangle } from "lucide-react";
import { loginSchema, type LoginFormValues } from "@/lib/validators";
import { api, ApiClientError } from "@/lib/api";
import { useAuth } from "@/hooks/useAuth";
import { useToast } from "@/components/ToastProvider";

function LoginFormInner() {
  const router = useRouter();
  const searchParams = useSearchParams();
  const nextPath = searchParams.get("next") || "/dashboard";
  const { setUser } = useAuth();
  const { pushToast } = useToast();
  const [serverError, setServerError] = useState<string | null>(null);

  const {
    register,
    handleSubmit,
    formState: { errors, isSubmitting },
  } = useForm<LoginFormValues>({
    resolver: zodResolver(loginSchema),
    defaultValues: { email: "", password: "" },
  });

  async function onSubmit(values: LoginFormValues) {
    setServerError(null);
    try {
      const res = await api.login(values);
      setUser(res.user);
      pushToast({ title: "Signed in", tone: "success" });
      router.push(nextPath.startsWith("/") ? nextPath : "/dashboard");
    } catch (err) {
      const msg = err instanceof ApiClientError ? err.message : "Sign in failed";
      setServerError(msg);
    }
  }

  return (
    <div className="flex min-h-screen items-center justify-center bg-[#070B14] px-4 py-12">
      <div className="w-full max-w-md space-y-6 rounded-2xl border border-slate-800/90 bg-[#0E1525] p-8 shadow-2xl">
        <div className="space-y-2 text-center">
          <Link href="/" className="mx-auto inline-flex items-center gap-2 text-white">
            <span className="flex h-9 w-9 items-center justify-center rounded-xl bg-gradient-to-br from-blue-500 to-violet-600">
              <Camera className="h-5 w-5" />
            </span>
            <span className="text-lg font-semibold tracking-tight">GRABPIC</span>
          </Link>
          <h1 className="pt-2 text-2xl font-semibold text-white">Organizer sign in</h1>
          <p className="text-sm text-slate-400">Access your events, QR codes, and photo storage.</p>
        </div>

        {serverError ? (
          <div
            role="alert"
            className="flex items-start gap-2.5 rounded-xl border border-rose-500/40 bg-rose-500/10 p-3 text-xs text-rose-200"
          >
            <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0 text-rose-400" />
            <span>{serverError}</span>
          </div>
        ) : null}

        <form onSubmit={handleSubmit(onSubmit)} noValidate className="space-y-4">
          <div>
            <label htmlFor="login-email" className="block text-xs font-medium text-slate-300">
              Email
            </label>
            <input
              id="login-email"
              type="email"
              autoComplete="email"
              {...register("email")}
              className="mt-1.5 w-full rounded-xl border border-slate-700 bg-[#070B14] px-3.5 py-2.5 text-sm text-white outline-none transition focus:border-blue-500"
              placeholder="organizer@university.edu"
            />
            {errors.email ? (
              <p className="mt-1 text-xs text-rose-400">{errors.email.message}</p>
            ) : null}
          </div>

          <div>
            <label htmlFor="login-password" className="block text-xs font-medium text-slate-300">
              Password
            </label>
            <input
              id="login-password"
              type="password"
              autoComplete="current-password"
              {...register("password")}
              className="mt-1.5 w-full rounded-xl border border-slate-700 bg-[#070B14] px-3.5 py-2.5 text-sm text-white outline-none transition focus:border-blue-500"
              placeholder="••••••••"
            />
            {errors.password ? (
              <p className="mt-1 text-xs text-rose-400">{errors.password.message}</p>
            ) : null}
          </div>

          <button
            type="submit"
            disabled={isSubmitting}
            className="w-full rounded-xl bg-gradient-to-r from-blue-600 to-violet-600 px-4 py-2.5 text-sm font-semibold text-white shadow-lg shadow-blue-600/20 transition hover:from-blue-500 hover:to-violet-500 disabled:opacity-60"
          >
            {isSubmitting ? "Signing in..." : "Sign In"}
          </button>
        </form>

        <p className="text-center text-xs text-slate-400">
          Need an organizer account?{" "}
          <Link href="/register" className="font-medium text-blue-400 hover:text-blue-300">
            Register
          </Link>
        </p>
      </div>
    </div>
  );
}

export default function LoginPage() {
  return (
    <Suspense fallback={<div className="min-h-screen bg-[#070B14]" />}>
      <LoginFormInner />
    </Suspense>
  );
}
