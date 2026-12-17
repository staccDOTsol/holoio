import { CommandCard, CommandLine } from "@/components/Command";
import { TextList } from "@/components/TextList";
import { Separator } from "@/components/ui/separator";

export function SpecializePage() {
  return (
    <>
      <h1 className="text-hero">Specialize</h1>

      <p className="mt-6 text-body text-text">Examples in. An expert out. The base does not change.</p>

      <div className="mt-8">
        <CommandCard>
          <CommandLine command="pip install holoio-swarm" copyLabel="Copy pip install command" />
          <CommandLine command="cargo install holoio-swarm" copyLabel="Copy cargo install command" />
          <CommandLine command="npm install holoio-sdk-ts" copyLabel="Copy npm install command" />
          <Separator className="my-3" />
          <CommandLine
            command="holo expert add ./data.jsonl --base <hash> --domain <name>"
            copyLabel="Copy holo expert add command"
          />
          <CommandLine command="holo expert status <id>" copyLabel="Copy holo expert status command" />
          <CommandLine command="holo expert pull <id>" copyLabel="Copy holo expert pull command" />
        </CommandCard>
        <p className="mt-4 text-body text-muted">
          holoio-swarm 0.3.0 on PyPI and crates.io. holoio-sdk-ts 0.1.0 on npm. Same verbs in Python and TypeScript:
          add, status, pull.
        </p>
        <p className="mt-2 text-body text-muted">The published pipeline is a local mock. It does not train. It does not serve.</p>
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
          <p className="text-text">Nothing you train is served until a verifier is assigned.</p>
          <p className="text-muted">Until then it stays on your machine.</p>
        </div>
      </section>
    </>
  );
}
