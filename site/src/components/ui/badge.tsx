import * as React from "react";
import { cva, type VariantProps } from "class-variance-authority";

import { cn } from "@/lib/utils";

const badgeVariants = cva(
  "inline-flex items-center justify-center whitespace-nowrap rounded-pill border px-3 py-1 font-sans text-meta font-medium leading-none",
  {
    variants: {
      tone: {
        neutral: "border-border bg-subtle text-muted",
        ok: "border-[rgba(130,199,157,0.30)] bg-[rgba(130,199,157,0.10)] text-ok",
        warn: "border-[rgba(216,179,108,0.30)] bg-[rgba(216,179,108,0.10)] text-warn",
        bad: "border-[rgba(220,143,143,0.30)] bg-[rgba(220,143,143,0.10)] text-bad",
      },
    },
    defaultVariants: {
      tone: "neutral",
    },
  },
);

export interface BadgeProps extends React.HTMLAttributes<HTMLSpanElement>, VariantProps<typeof badgeVariants> {}

function Badge({ className, tone, ...props }: BadgeProps) {
  return <span className={cn(badgeVariants({ tone }), className)} {...props} />;
}

export { Badge, badgeVariants };
