import { Link } from "react-router-dom";

import { Separator } from "@/components/ui/separator";
import { ONION_DOWNLOADS_HOST, ONION_SITE_HOST } from "@/lib/pitch";

const links = [
  { to: "/run", label: "Run" },
  { to: "/specialize", label: "Specialize" },
  { to: "/bench", label: "Bench" },
  { to: "/downloads", label: "Downloads" },
];

export function SiteFooter() {
  return (
    <footer className="mx-auto w-full max-w-[1120px] px-4 pb-8 pt-12 sm:px-6">
      <div className="w-full max-w-[68ch]">
        <Separator />
        <div className="flex flex-wrap items-center gap-1 pt-2">
          <Link
            to="/"
            className="inline-flex min-h-[44px] min-w-[44px] items-center justify-center rounded-control px-2 text-meta text-muted hover:text-text focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-accent focus-visible:ring-offset-2 focus-visible:ring-offset-bg"
          >
            Holo
          </Link>
          {links.map((link) => (
            <Link
              key={link.to}
              to={link.to}
              className="inline-flex min-h-[44px] min-w-[44px] items-center justify-center rounded-control px-2 text-meta text-muted hover:text-text focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-accent focus-visible:ring-offset-2 focus-visible:ring-offset-bg"
            >
              {link.label}
            </Link>
          ))}
          <a
            href={`http://${ONION_SITE_HOST}/`}
            className="inline-flex min-h-[44px] min-w-[44px] items-center justify-center rounded-control px-2 text-meta text-muted underline underline-offset-4 hover:text-text focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-accent focus-visible:ring-offset-2 focus-visible:ring-offset-bg"
          >
            Tor site
          </a>
          <a
            href={`http://${ONION_DOWNLOADS_HOST}/`}
            className="inline-flex min-h-[44px] min-w-[44px] items-center justify-center rounded-control px-2 text-meta text-muted underline underline-offset-4 hover:text-text focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-accent focus-visible:ring-offset-2 focus-visible:ring-offset-bg"
          >
            Tor downloads
          </a>
        </div>
      </div>
    </footer>
  );
}
