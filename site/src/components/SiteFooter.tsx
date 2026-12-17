import { Link } from "react-router-dom";

import { Separator } from "@/components/ui/separator";

export function SiteFooter() {
  return (
    <footer className="mx-auto w-full max-w-[1120px] px-4 pb-8 pt-12 sm:px-6">
      <div className="w-full max-w-[68ch]">
        <Separator />
        <div className="-ml-2 pt-2">
          <Link
            to="/"
            className="inline-flex min-h-[44px] min-w-[44px] items-center justify-center rounded-control px-2 text-meta text-muted hover:text-text focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-accent focus-visible:ring-offset-2 focus-visible:ring-offset-bg"
          >
            Holo
          </Link>
        </div>
      </div>
    </footer>
  );
}
