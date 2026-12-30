import type { Metadata } from "next";
import { Geist, Geist_Mono } from "next/font/google";
import "./globals.css";
import { Sidebar } from "@/components/Sidebar";
import { DashboardAuthGate } from "@/components/DashboardAuthGate";

const geistSans = Geist({
  variable: "--font-geist-sans",
  subsets: ["latin"],
});

const geistMono = Geist_Mono({
  variable: "--font-geist-mono",
  subsets: ["latin"],
});

export const metadata: Metadata = {
  title: "AI Model Router — Control & Observability Dashboard",
  description: "Developer control console and real-time observability for AI Model Router",
};

export default function RootLayout({
  children,
}: {
  children: React.ReactNode;
}) {
  return (
    <html
      lang="en"
      className={`${geistSans.variable} ${geistMono.variable} dark h-full antialiased`}
    >
      <body className="min-h-full bg-zinc-950 text-zinc-100 flex">
        <Sidebar />
        <main className="flex-1 ml-64 min-h-screen bg-zinc-950 p-6 md:p-8 max-w-7xl">
          <DashboardAuthGate>{children}</DashboardAuthGate>
        </main>
      </body>
    </html>
  );
}
