import type { Metadata } from "next";
import Link from "next/link";
import "./globals.css";

export const metadata: Metadata = {
  title: "Renewz",
  description: "Evidence-backed capability assessment",
};

export default function RootLayout({ children }: { children: React.ReactNode }) {
  return (
    <html lang="en">
      <body>
        <header className="top">
          <Link href="/" className="brand">
            Renewz
          </Link>
          <span className="muted">Capability assessment · human-reviewed · no automatic rejection</span>
        </header>
        <main>{children}</main>
      </body>
    </html>
  );
}
