import { cn } from "@/lib/utils";

type TextListProps = {
  label: string;
  items: string[];
  tone?: "text" | "muted";
  className?: string;
};

export function TextList({ label, items, tone = "text", className }: TextListProps) {
  return (
    <section className={className}>
      <h2 className="text-meta font-medium text-muted">{label}</h2>
      <ul className={cn("mt-3 flex flex-col gap-2 pl-4 text-body", tone === "muted" ? "text-muted" : "text-text")}>
        {items.map((item) => (
          <li key={item}>{item}</li>
        ))}
      </ul>
    </section>
  );
}
