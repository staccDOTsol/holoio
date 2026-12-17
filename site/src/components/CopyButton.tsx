import * as React from "react";

import { Button } from "@/components/ui/button";
import { cn } from "@/lib/utils";

type CopyState = "idle" | "copied" | "failed";

type CopyButtonProps = {
  text: string;
  label: string;
  disabled?: boolean;
  className?: string;
};

export function CopyButton({ text, label, disabled = false, className }: CopyButtonProps) {
  const [state, setState] = React.useState<CopyState>("idle");
  const timerRef = React.useRef<number | null>(null);

  React.useEffect(() => {
    return () => {
      if (timerRef.current !== null) {
        window.clearTimeout(timerRef.current);
      }
    };
  }, []);

  const handleCopy = async () => {
    if (disabled) return;

    if (timerRef.current !== null) {
      window.clearTimeout(timerRef.current);
      timerRef.current = null;
    }

    try {
      if (!navigator.clipboard || typeof navigator.clipboard.writeText !== "function") {
        throw new Error("Clipboard unavailable");
      }
      await navigator.clipboard.writeText(text);
      setState("copied");
    } catch {
      setState("failed");
    }

    timerRef.current = window.setTimeout(() => {
      setState("idle");
      timerRef.current = null;
    }, 1500);
  };

  const visible = state === "copied" ? "Copied" : state === "failed" ? "Copy failed" : "Copy";
  const announcement = state === "copied" ? "Copied" : state === "failed" ? "Copy failed" : "";

  return (
    <>
      <Button
        type="button"
        variant="quiet"
        size="compact"
        disabled={disabled}
        onClick={handleCopy}
        className={cn("shrink-0", className)}
        aria-label={disabled ? `${label} unavailable. Not shipped.` : label}
        title={disabled ? "Not shipped" : undefined}
      >
        {visible}
      </Button>
      <span className="sr-only" role="status" aria-live="polite">
        {announcement}
      </span>
    </>
  );
}
