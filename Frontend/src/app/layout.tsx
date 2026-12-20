import type { Metadata, Viewport } from "next";
import { Fraunces, Instrument_Sans } from "next/font/google";
import "./globals.css";

const fraunces = Fraunces({
  variable: "--font-fraunces",
  subsets: ["latin"],
  style: ["normal", "italic"],
  axes: ["SOFT", "WONK", "opsz"],
  display: "swap",
});

const instrumentSans = Instrument_Sans({
  variable: "--font-instrument",
  subsets: ["latin"],
  display: "swap",
});

const description =
  "Every family recipe has an andaaz. Share a recording of a family member cooking and keep their words, their hands and their recipe for the people who come next.";

export const metadata: Metadata = {
  title: "Andaaz Se — Preserve your family's recipes",
  description,
  applicationName: "Andaaz Se",
  openGraph: {
    title: "Andaaz Se — Preserve your family's recipes",
    description,
    siteName: "Andaaz Se",
    type: "website",
  },
};

export const viewport: Viewport = {
  themeColor: "#f6efe3",
};

export default function RootLayout({ children }: LayoutProps<"/">) {
  return (
    <html lang="en" className={`${fraunces.variable} ${instrumentSans.variable}`}>
      <body className="min-h-dvh bg-cream text-ink antialiased">
        <a
          href="#main"
          className="sr-only focus:not-sr-only focus:fixed focus:left-4 focus:top-4 focus:z-50 focus:rounded-md focus:bg-ink focus:px-4 focus:py-3 focus:text-paper"
        >
          Skip to content
        </a>
        {children}
      </body>
    </html>
  );
}
