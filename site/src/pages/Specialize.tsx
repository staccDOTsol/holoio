import { useState } from "react";

import { CommandCard, CommandLine } from "@/components/Command";
import { TextList } from "@/components/TextList";
import { Button } from "@/components/ui/button";
import { Separator } from "@/components/ui/separator";

type Example = { prompt: string; completion: string };

function parseJsonl(text: string): { lines: Example[]; refused: string[] } {
  const lines: Example[] = [];
  const refused: string[] = [];
  for (const raw of text.split(/\r?\n/)) {
    const line = raw.trim();
    if (!line) continue;
    try {
      const parsed = JSON.parse(line) as Record<string, unknown>;
      const prompt = typeof parsed.prompt === "string" ? parsed.prompt : "";
      const completion = typeof parsed.completion === "string" ? parsed.completion : "";
      if (!prompt.trim() || !completion.trim()) refused.push("missing a key");
      else lines.push({ prompt, completion });
    } catch {
      refused.push("not that jsonl");
    }
  }
  return { lines, refused };
}

const inputClass =
  "min-h-[44px] w-full rounded-control border border-border bg-elevated px-3 text-body text-text placeholder:text-faint focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-accent focus-visible:ring-offset-2 focus-visible:ring-offset-bg";

export function SpecializePage() {
  const [baseHash, setBaseHash] = useState("");
  const [domain, setDomain] = useState("");
  const [prompt, setPrompt] = useState("");
  const [completion, setCompletion] = useState("");
  const [examples, setExamples] = useState<Example[]>([]);
  const [refused, setRefused] = useState<string[]>([]);

  const addExample = () => {
    if (!prompt.trim() || !completion.trim()) {
      setRefused(["empty"]);
      return;
    }
    setExamples((prev) => [...prev, { prompt, completion }]);
    setPrompt("");
    setCompletion("");
    setRefused([]);
  };

  const importJsonl = async (file: File | undefined) => {
    if (!file) return;
    const text = await file.text();
    const parsed = parseJsonl(text);
    setExamples((prev) => [...prev, ...parsed.lines]);
    setRefused(parsed.refused.length ? parsed.refused : []);
  };

  const saveJsonl = () => {
    if (examples.length === 0) return;
    const body = examples.map((example) => JSON.stringify(example)).join("\n") + "\n";
    const url = URL.createObjectURL(new Blob([body], { type: "application/jsonl" }));
    const link = document.createElement("a");
    link.href = url;
    link.download = "examples.jsonl";
    link.click();
    URL.revokeObjectURL(url);
  };

  return (
    <>
      <h1 className="text-hero">Specialize</h1>

      <p className="mt-6 text-body text-text">Examples in. An expert out. The base does not change.</p>

      <section className="mt-8 flex flex-col gap-4">
        <div className="grid gap-4 sm:grid-cols-2">
          <label className="flex flex-col gap-1 text-meta text-muted">
            Base hash
            <input className={inputClass} value={baseHash} onChange={(event) => setBaseHash(event.target.value)} placeholder="base hash" />
          </label>
          <label className="flex flex-col gap-1 text-meta text-muted">
            Domain
            <input className={inputClass} value={domain} onChange={(event) => setDomain(event.target.value)} placeholder="domain" />
          </label>
        </div>
        <label className="flex flex-col gap-1 text-meta text-muted">
          Prompt
          <textarea className={`${inputClass} min-h-[88px] py-2`} value={prompt} onChange={(event) => setPrompt(event.target.value)} />
        </label>
        <label className="flex flex-col gap-1 text-meta text-muted">
          Completion
          <textarea className={`${inputClass} min-h-[88px] py-2`} value={completion} onChange={(event) => setCompletion(event.target.value)} />
        </label>
        <div className="flex flex-wrap items-center gap-3">
          <Button type="button" variant="ghost" size="compact" onClick={addExample}>
            Add
          </Button>
          <Button type="button" variant="ghost" size="compact" onClick={saveJsonl} disabled={examples.length === 0}>
            Save jsonl
          </Button>
          <label className="inline-flex min-h-[44px] cursor-pointer items-center text-meta text-muted underline-offset-4 hover:text-text hover:underline">
            Load .jsonl
            <input
              type="file"
              accept=".jsonl,application/json"
              className="sr-only"
              onChange={(event) => void importJsonl(event.target.files?.[0])}
            />
          </label>
        </div>
        {examples.length > 0 ? <p className="text-meta text-muted">{examples.length} lines ready. The file stays in the browser.</p> : null}
        {refused.length > 0 ? <p className="text-meta text-muted">Refused lines: {refused.join(", ")}.</p> : null}
        {baseHash || domain ? (
          <p className="text-meta text-muted">Base and domain stay in this browser. The browser form does not train. The SDK trains, evaluates, and serves on your machine.</p>
        ) : (
          <p className="text-meta text-muted">The browser form does not train; the file stays in the browser. The SDK trains, evaluates, and serves on your machine.</p>
        )}
      </section>

      <div className="mt-12">
        <CommandCard>
          <CommandLine command="pip install holoio-swarm" copyLabel="Copy pip install command" prompt={false} />
          <Separator className="my-3" />
          <CommandLine command="cargo install holoio-swarm" copyLabel="Copy cargo install command" prompt={false} />
          <Separator className="my-3" />
          <CommandLine
            command="holo expert add ./data.jsonl --base <hash> --domain <name>"
            copyLabel="Copy holo expert add command"
          />
          <Separator className="my-3" />
          <CommandLine command="holo expert status <id>" copyLabel="Copy holo expert status command" />
          <Separator className="my-3" />
          <CommandLine command="holo expert pull <id>" copyLabel="Copy holo expert pull command" />
        </CommandCard>
        <div className="mt-4 flex flex-col gap-1 text-body text-muted">
          <p>Real local training: a LoRA adapter is trained by gradient descent on verified examples only.</p>
          <p>Evaluation measures held-out, canary, and reference losses on the trained weights.</p>
          <p>Serving decodes completions from the pinned trained adapter. No network.</p>
        </div>
        <p className="mt-4 text-meta text-muted">holoio-swarm 0.4.0 on PyPI and crates.io.</p>
        <p className="mt-4 text-body text-muted">Same verbs in Python and Rust: add, status, pull.</p>
      </div>

      <TextList
        className="mt-12"
        label="Will not take"
        tone="muted"
        items={["a quant", "the wrong base", "a paid answer that failed the check", "a check you signed yourself"]}
      />

      <section className="mt-8">
        <h2 className="text-meta font-medium text-muted">Local only</h2>
        <div className="mt-3 flex flex-col gap-1 pl-4 text-body">
          <p className="text-text">Training, evaluation, and serving run on your machine.</p>
          <p className="text-muted">Verified examples only. Quantized artifacts, wrong base hashes, and failed checks are rejected.</p>
        </div>
      </section>
    </>
  );
}
