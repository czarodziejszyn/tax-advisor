import type { Metadata } from "next";
import { Geist, Geist_Mono } from "next/font/google";
import Link from "next/link";

import "./globals.css";

// latin-ext carries Polish diacritics (ą, ę, ł, ś, ż, ...)
const geistSans = Geist({ variable: "--font-geist-sans", subsets: ["latin", "latin-ext"] });
const geistMono = Geist_Mono({ variable: "--font-geist-mono", subsets: ["latin", "latin-ext"] });

export const metadata: Metadata = {
  title: "Doradca Podatkowy AI",
  description: "Asystent podatkowy dla JDG, freelancerów oraz umów zlecenia i o dzieło — z odnośnikami do przepisów.",
};

export default function RootLayout({ children }: LayoutProps<"/">) {
  return (
    <html lang="pl" className={`${geistSans.variable} ${geistMono.variable} h-full antialiased`}>
      <body className="flex min-h-full flex-col">
        <header className="sticky top-0 z-20 border-b border-zinc-200 bg-[var(--background)]/90 backdrop-blur dark:border-zinc-800">
          <nav className="mx-auto flex h-14 w-full max-w-5xl items-center gap-6 px-4 text-sm">
            <Link href="/" className="font-semibold">
              Doradca Podatkowy <span className="text-emerald-600">AI</span>
            </Link>
            <Link href="/" className="text-zinc-600 hover:text-zinc-900 dark:text-zinc-400 dark:hover:text-zinc-100">
              Czat
            </Link>
            <Link href="/kalkulatory" className="text-zinc-600 hover:text-zinc-900 dark:text-zinc-400 dark:hover:text-zinc-100">
              Kalkulatory
            </Link>
            <span className="ml-auto hidden text-xs text-zinc-400 sm:inline">Nie stanowi porady podatkowej</span>
          </nav>
        </header>
        <main className="flex flex-1 flex-col">{children}</main>
      </body>
    </html>
  );
}
