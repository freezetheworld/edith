import type { Metadata } from "next";
import { Geist_Mono, Outfit } from "next/font/google";
import "./globals.css";
import { cn } from "@/lib/utils";

// The platform's type and theme, so Sanctuary looks like the rest of the ecosystem.
const sans = Outfit({ subsets: ["latin"], variable: "--font-sans" });
const heading = Outfit({ subsets: ["latin"], variable: "--font-heading" });

const geistMono = Geist_Mono({
  variable: "--font-geist-mono",
  subsets: ["latin"],
});

export const metadata: Metadata = {
  title: { default: "Sanctuary", template: "%s · Sanctuary" },
  description: "Personal dashboard.",
};

const themeScript = `try{document.documentElement.dataset.motionLevel=localStorage.getItem("sanctuary:motion")||"lively";var t=localStorage.getItem("theme");if(t!=="light"&&(t!=="system"||matchMedia("(prefers-color-scheme: dark)").matches))document.documentElement.classList.add("dark")}catch(e){}`;

export default function RootLayout({ children }: LayoutProps<"/">) {
  return (
    <html
      lang="en"
      suppressHydrationWarning
      className={cn("h-full antialiased font-sans", geistMono.variable, sans.variable, heading.variable)}
    >
      <body className="h-full">
        {/* Raw HTML, not a <script> element: React 19 warns on script elements it renders, but the browser still runs this one while parsing the page, before first paint. */}
        <div dangerouslySetInnerHTML={{ __html: `<script>${themeScript}</script>` }} hidden suppressHydrationWarning />
        {children}
      </body>
    </html>
  );
}
