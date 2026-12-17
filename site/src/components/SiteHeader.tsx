import { NavLink } from "react-router-dom";

import { cn } from "@/lib/utils";

const links = [
  { to: "/run", label: "Run" },
  { to: "/specialize", label: "Specialize" },
  { to: "/receipt", label: "Receipt" },
  { to: "/status", label: "Status" },
  { to: "/bench", label: "Bench" },
  { to: "/why", label: "Why us" },
  { to: "/whitepaper", label: "Whitepaper" },
  { to: "/downloads", label: "Downloads" },
];

export function SiteHeader() {
  return (
    <header className="mx-auto w-full max-w-[1120px] px-4 py-2 sm:px-6 sm:py-4">
      <div className="w-full max-w-[68ch]">
        <nav aria-label="Primary" className="flex flex-wrap items-center justify-end gap-1 sm:gap-2">
          {links.map((link) => (
            <NavLink
              key={link.to}
              to={link.to}
              className={({ isActive }) =>
                cn(
                  "inline-flex min-h-[44px] min-w-[44px] items-center justify-center rounded-control px-1 text-meta focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-accent focus-visible:ring-offset-2 focus-visible:ring-offset-bg sm:px-2",
                  isActive ? "text-text" : "text-muted hover:text-text",
                )
              }
            >
              {link.label}
            </NavLink>
          ))}
        </nav>
      </div>
    </header>
  );
}
