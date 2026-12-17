import { Badge } from "@/components/ui/badge";
import { MILESTONES, type MilestoneState } from "@/lib/milestones";

const TONE: Record<MilestoneState, "ok" | "warn" | "neutral" | "bad"> = {
  done: "ok",
  active: "warn",
  pending: "neutral",
  failed: "bad",
  blocked: "bad",
};

const LABEL: Record<MilestoneState, string> = {
  done: "Done",
  active: "In progress",
  pending: "Next",
  failed: "Failed",
  blocked: "Blocked",
};

export function Milestones() {
  return (
    <section className="mt-10" aria-label="Milestones">
      <h2 className="text-meta font-medium text-muted">Milestones</h2>
      <ol className="mt-3 flex flex-col gap-4">
        {MILESTONES.map((m) => (
          <li key={m.id} className="min-w-0 border-t border-border pt-3">
            <div className="flex flex-wrap items-center gap-2">
              <Badge tone={TONE[m.state]}>{LABEL[m.state]}</Badge>
              <span className="font-mono text-meta text-muted">{m.date}</span>
              <span className="text-body font-medium text-text">{m.title}</span>
            </div>
            <p className="mt-1 break-words text-meta text-muted">
              {m.detail}
              {m.href ? (
                <>
                  {" "}
                  <a
                    href={m.href}
                    className="inline-flex min-h-[44px] min-w-[44px] items-center justify-center break-all px-1 underline underline-offset-4 hover:text-text"
                    target={m.href.startsWith("http") ? "_blank" : undefined}
                    rel={m.href.startsWith("http") ? "noreferrer" : undefined}
                  >
                    {m.hrefLabel ?? m.href}
                  </a>
                </>
              ) : null}
            </p>
          </li>
        ))}
      </ol>
    </section>
  );
}
