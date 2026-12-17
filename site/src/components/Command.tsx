import * as React from "react";

import { CopyButton } from "@/components/CopyButton";
import { Card } from "@/components/ui/card";
import { cn } from "@/lib/utils";

type CommandCardProps = {
  children: React.ReactNode;
  className?: string;
};

export function CommandCard({ children, className }: CommandCardProps) {
  return <Card className={cn("rounded-card p-4", className)}>{children}</Card>;
}

type CommandLineProps = {
  command: string;
  copyLabel: string;
  disabled?: boolean;
  prompt?: boolean;
};

export function CommandLine({ command, copyLabel, disabled = false, prompt = true }: CommandLineProps) {
  return (
    <div className="flex items-center gap-3">
      <div className="min-w-0 flex-1 font-mono text-meta leading-[1.5] text-text">
        {prompt ? (
          <span aria-hidden="true" className="select-none text-faint">
            ${" "}
          </span>
        ) : null}
        <span className="[overflow-wrap:anywhere]">{command}</span>
      </div>
      <CopyButton text={command} label={copyLabel} disabled={disabled} />
    </div>
  );
}
