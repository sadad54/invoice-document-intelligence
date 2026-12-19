import type { Metadata } from "next";
import Link from "next/link";
import Providers from "./providers";
import "./globals.css";

export const metadata: Metadata = {
  title: "Document Intelligence",
  description: "Invoice extraction, validation and review",
};

const NAV = [
  { href: "/", label: "Documents" },
  { href: "/upload", label: "Upload" },
  { href: "/review", label: "Review queue" },
  { href: "/search", label: "Search" },
];

export default function RootLayout({ children }: Readonly<{ children: React.ReactNode }>) {
  return (
    <html lang="en">
      <body className="min-h-screen bg-slate-50 text-slate-900 antialiased">
        <Providers>
          <header className="sticky top-0 z-20 border-b border-slate-200 bg-white/90 backdrop-blur">
            <nav className="mx-auto flex max-w-[1600px] items-center gap-6 px-6 py-3">
              <Link href="/" className="font-semibold text-slate-900">
                Document&nbsp;Intelligence
              </Link>
              <div className="flex gap-1 text-sm">
                {NAV.map((n) => (
                  <Link key={n.href} href={n.href} className="rounded-md px-3 py-1.5 text-slate-600 hover:bg-slate-100 hover:text-slate-900">
                    {n.label}
                  </Link>
                ))}
              </div>
            </nav>
          </header>
          <main className="mx-auto max-w-[1600px] px-6 py-8">{children}</main>
        </Providers>
      </body>
    </html>
  );
}
