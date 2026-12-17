import { useEffect } from "react";
import { Route, Routes, useLocation } from "react-router-dom";

import { SiteFooter } from "@/components/SiteFooter";
import { SiteHeader } from "@/components/SiteHeader";
import { Badge } from "@/components/ui/badge";
import { PAGE_META } from "@/lib/meta";
import { PITCH_BODY, PITCH_HEADLINE } from "@/lib/pitch";
import { BenchPage } from "@/pages/Bench";
import { DownloadsPage } from "@/pages/Downloads";
import { HomePage } from "@/pages/Home";
import { ReceiptPage } from "@/pages/Receipt";
import { RunPage } from "@/pages/Run";
import { SpecializePage } from "@/pages/Specialize";
import { StatusPage } from "@/pages/Status";
import { WhitepaperPage } from "@/pages/Whitepaper";
import { WhyPage } from "@/pages/Why";

function RouteEffects() {
  const { pathname } = useLocation();

  useEffect(() => {
    window.scrollTo(0, 0);
  }, [pathname]);

  useEffect(() => {
    const meta = PAGE_META[pathname] ?? PAGE_META["/"];
    document.title = meta.title;
    const description = document.querySelector('meta[name="description"]');
    if (description) {
      description.setAttribute("content", meta.description);
    }
  }, [pathname]);

  return null;
}

export function App() {
  const { pathname } = useLocation();
  const wide = pathname === "/bench" || pathname === "/why" || pathname === "/whitepaper" || pathname === "/downloads";

  return (
    <div className="flex min-h-screen flex-col bg-bg text-text">
      <RouteEffects />
      <SiteHeader />
      <main className="mx-auto w-full max-w-[1120px] flex-1 px-4 pt-6 sm:px-6 sm:pt-12">
        <div className="mb-6 flex max-w-[68ch] flex-wrap items-center gap-2 border-y border-border py-2 text-meta">
          <Badge tone="bad">! Warning</Badge>
          <span className="text-muted">WIP. Most of this is not proven yet.</span>
        </div>
        <section aria-label="Pitch" className="mb-6 max-w-[68ch] border-b border-border pb-4">
          <p className="break-words text-meta text-muted [overflow-wrap:anywhere]">
            <span className="font-medium text-text">{PITCH_HEADLINE}</span> {PITCH_BODY}
          </p>
        </section>
        <div className={wide ? "w-full" : "w-full max-w-[68ch]"}>
          <Routes>
            <Route path="/" element={<HomePage />} />
            <Route path="/run" element={<RunPage />} />
            <Route path="/specialize" element={<SpecializePage />} />
            <Route path="/receipt" element={<ReceiptPage />} />
            <Route path="/status" element={<StatusPage />} />
            <Route path="/bench" element={<BenchPage />} />
            <Route path="/why" element={<WhyPage />} />
            <Route path="/whitepaper" element={<WhitepaperPage />} />
            <Route path="/downloads" element={<DownloadsPage />} />
            <Route path="*" element={<HomePage />} />
          </Routes>
        </div>
      </main>
      <SiteFooter />
    </div>
  );
}
