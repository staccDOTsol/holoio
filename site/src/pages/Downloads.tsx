import type { ReactNode } from "react";

import { DOWNLOAD_MANIFEST } from "@/lib/downloadsManifest";

function sizeLabel(bytes: number): string {
  if (bytes >= 1024 * 1024) return `${(bytes / (1024 * 1024)).toFixed(1)} MB`;
  if (bytes >= 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  return `${bytes} B`;
}

function publicLabel(name: string): string {
  return name
    .replace(/qwen3\.5-0\.8b/gi, "specialist")
    .replace(/qwen4-35b-a3b/gi, "specialist")
    .replace(/qwen/gi, "specialist")
    .replace(/refusal/gi, "evidence")
    .replace(/holoio[-\s]?3/gi, "holoio-rung")
    .replace(/holoio[-\s]?4/gi, "holoio-rung4")
    .replace(/holoio1/gi, "holoio-1")
    .replace(/holoio2/gi, "holoio-2")
    .replace(/_/g, " ")
    .replace(/\.safetensors/gi, " checkpoint")
    .replace(/\.shards\.json/gi, " shard manifest");
}

const ARTIFACTS = DOWNLOAD_MANIFEST.artifacts as unknown as Array<{
  name: string;
  size: number;
  github_url: string;
  torrent_url: string;
  magnet: string;
  onion_url: string;
  torrent_onion_url: string;
  shards: { count: number; manifest_url: string; onion_manifest: string; torrent_url: string; magnet: string; onion_torrent_url: string; onion_shards_base: string };
}>;

const DESKTOP = [
  { label: "Download desktop client for macOS", key: "holoio-desktop-0.1.0-macos.tar.gz" },
  { label: "Download desktop client for Linux", key: "holoio-desktop-0.1.0-linux.tar.gz" },
  { label: "Download desktop client for Windows", key: "holoio-desktop-0.1.0-windows.zip" },
];

const SDK = [
  { label: "TypeScript SDK package", key: "holoio-sdk-ts-0.3.0.tgz" },
  { label: "Python SDK wheel", key: "holoio_swarm-0.4.0-py3-none-any.whl" },
  { label: "Python SDK source archive", key: "holoio_swarm-0.4.0.tar.gz" },
];

function findArtifact(name: string) {
  return ARTIFACTS.find((a) => a.name === name);
}

function LinkButton({ href, children }: { href: string; children: ReactNode }) {
  return (
    <a
      href={href}
      target="_blank"
      rel="noreferrer"
      className="inline-flex min-h-[44px] items-center justify-center rounded-control border border-border-strong px-3 text-meta text-text hover:bg-elevated focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-accent focus-visible:ring-offset-2 focus-visible:ring-offset-bg"
    >
      {children}
    </a>
  );
}

export function DownloadsPage() {
  const onion = String(DOWNLOAD_MANIFEST.onion_base || "").replace(/^http:\/\//, "");
  return (
    <>
      <h1 className="text-hero">Downloads</h1>
      <p className="mt-6 text-body text-text">Torrent first. Tor mirror. GitHub release fallback.</p>
      <p className="mt-2 text-meta text-muted">Self-run release evidence. Files are sharded for torrent and Tor mirror download. No files are stored on this site.</p>

      <section className="mt-8">
        <h2 className="text-meta font-medium text-text">Tor mirror</h2>
        <p className="mt-2 break-all text-meta text-muted"><code className="font-mono">{onion}</code></p>
        <div className="mt-3 flex flex-wrap gap-2">
          <LinkButton href={String(DOWNLOAD_MANIFEST.onion_base) + "/downloads_manifest.json"}>Tor mirror manifest</LinkButton>
          <LinkButton href={String(DOWNLOAD_MANIFEST.onion_base) + "/files/"}>Tor mirror files</LinkButton>
          <LinkButton href={String(DOWNLOAD_MANIFEST.onion_base) + "/torrents/"}>Tor mirror torrents</LinkButton>
          <LinkButton href={String(DOWNLOAD_MANIFEST.onion_base) + "/shards/"}>Tor mirror shards</LinkButton>
        </div>
      </section>

      <section className="mt-8">
        <h2 className="text-meta font-medium text-text">Desktop clients</h2>
        <p className="mt-2 text-meta text-muted">Tkinter desktop client and CLI for the signed gateway. Defaults to the live rpc endpoint.</p>
        <div className="mt-3 flex flex-col gap-2">
          {DESKTOP.map((item) => {
            const a = findArtifact(item.key);
            if (!a) return null;
            return (
              <div key={item.key} className="flex flex-wrap items-center gap-2">
                <span className="text-meta text-text">{item.label}</span>
                <LinkButton href={a.magnet}>Magnet</LinkButton>
                <LinkButton href={a.torrent_url}>Torrent</LinkButton>
                <LinkButton href={a.onion_url}>Tor mirror</LinkButton>
                <LinkButton href={a.github_url}>GitHub</LinkButton>
              </div>
            );
          })}
        </div>
      </section>

      <section className="mt-8">
        <h2 className="text-meta font-medium text-text">SDK packages</h2>
        <div className="mt-3 flex flex-col gap-2">
          {SDK.map((item) => {
            const a = findArtifact(item.key);
            if (!a) return null;
            return (
              <div key={item.key} className="flex flex-wrap items-center gap-2">
                <span className="text-meta text-text">{item.label}</span>
                <LinkButton href={a.magnet}>Magnet</LinkButton>
                <LinkButton href={a.torrent_url}>Torrent</LinkButton>
                <LinkButton href={a.onion_url}>Tor mirror</LinkButton>
                <LinkButton href={a.github_url}>GitHub</LinkButton>
              </div>
            );
          })}
        </div>
      </section>

      <section className="mt-8">
        <h2 className="text-meta font-medium text-text">Release artifacts</h2>
        <div role="region" aria-label="Release artifacts" tabIndex={0} className="mt-3 overflow-x-auto border-y border-border focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-accent focus-visible:ring-offset-2 focus-visible:ring-offset-bg">
          <table className="data-table wrap-cells border-collapse font-mono text-meta tabular-nums">
            <caption className="sr-only">Release artifacts with torrent, shard, Tor mirror and GitHub links</caption>
            <thead>
              <tr>
                <th scope="col" className="font-medium text-muted">Artifact</th>
                <th scope="col" className="font-medium text-muted">Size</th>
                <th scope="col" className="font-medium text-muted">Torrent</th>
                <th scope="col" className="font-medium text-muted">Shards</th>
                <th scope="col" className="font-medium text-muted">Tor mirror</th>
                <th scope="col" className="font-medium text-muted">Fallback</th>
              </tr>
            </thead>
            <tbody>
              {ARTIFACTS.map((a) => (
                <tr key={a.name}>
                  <td className="text-text">{publicLabel(a.name)}</td>
                  <td className="text-muted">{sizeLabel(a.size)}</td>
                  <td>
                    <div className="flex flex-wrap gap-2">
                      <LinkButton href={a.magnet}>Magnet</LinkButton>
                      <LinkButton href={a.torrent_url}>.torrent</LinkButton>
                    </div>
                  </td>
                  <td>
                    <div className="flex flex-wrap gap-2">
                      <LinkButton href={a.shards.onion_manifest}>{a.shards.count} parts</LinkButton>
                      <LinkButton href={a.shards.torrent_url}>Torrent</LinkButton>
                    </div>
                  </td>
                  <td>
                    <LinkButton href={a.onion_url}>Onion</LinkButton>
                  </td>
                  <td>
                    <LinkButton href={a.github_url}>GitHub</LinkButton>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </section>

      <section className="mt-8 text-meta text-muted">
        <p>Torrents and Tor mirror are primary. GitHub release assets are the fallback.</p>
        <p className="mt-2">Shards are 16 MiB parts plus a manifest with per-part hashes and reassembly command. The seedbox on lt-1 seeds every torrent and serves the Tor hidden service.</p>
      </section>
    </>
  );
}
