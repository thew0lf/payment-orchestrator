import type { Metadata } from "next";

import "./globals.css";

export const metadata: Metadata = {
  title: { default: "Payment Orchestrator", template: "%s · Payment Orchestrator" },
  description: "Operator console for the Payment Orchestrator reference platform.",
  robots: { index: false, follow: false },
};

export default function RootLayout({ children }: { children: React.ReactNode }) {
  return (
    <html lang="en">
      <body className="min-h-screen antialiased">{children}</body>
    </html>
  );
}
