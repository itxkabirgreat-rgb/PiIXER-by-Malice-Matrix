import type { Metadata } from "next";
import "./globals.css";
import { ToastProvider } from "@/components/ToastProvider";
import { AuthProvider } from "@/hooks/useAuth";

export const metadata: Metadata = {
  title: "GRABPIC — AI-Powered Event Photo Platform",
  description:
    "Organize large university events, manage local or private cloud storage, generate dynamic QR codes, and ingest high-volume event photo libraries.",
};

export default function RootLayout({
  children,
}: Readonly<{
  children: React.ReactNode;
}>) {
  return (
    <html lang="en" className="dark">
      <body className="min-h-screen bg-[#070B14] text-slate-100 antialiased">
        <ToastProvider>
          <AuthProvider>{children}</AuthProvider>
        </ToastProvider>
      </body>
    </html>
  );
}
