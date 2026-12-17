import { mkdirSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import { dirname, resolve } from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";

const root = resolve(dirname(fileURLToPath(import.meta.url)), "..");
const dist = resolve(root, "dist");
const ssrDir = resolve(root, ".ssr");

const PITCH =
  "Privacy first. Abliterated first. No operator. No account. No tracking scripts. Models abliterated by default with signed receipts. Same site hosted on Tor: ngdvblcxyxatwwm453lijliu6kt5lekfieoil6qx6a45kakoncshczid.onion.";

const routes = [
  { path: "/", title: "Holo", description: PITCH },
  { path: "/run", title: "Run - Holo", description: `${PITCH} Run it. Two models. Signed receipts.` },
  {
    path: "/specialize",
    title: "Specialize - Holo",
    description: `${PITCH} Examples in. An expert out. The base does not change.`,
  },
  {
    path: "/receipt",
    title: "Receipt - Holo",
    description: `${PITCH} On a successful call: model_sha, input_sha, output_sha, body, slot, signature.`,
  },
  {
    path: "/status",
    title: "Status - Holo",
    description: `${PITCH} HoloIO-1, HoloIO-2, receipts, models, bench, payments, and what is not yet.`,
  },
  {
    path: "/bench",
    title: "Bench - Holo",
    description: `${PITCH} A finished bench cycle, or Not yet.`,
  },
  {
    path: "/why",
    title: "Why us - Holo",
    description: `${PITCH} Comparison by axis, HoloIO now, and HoloIO endgame.`,
  },
  {
    path: "/whitepaper",
    title: "Whitepaper - Holo",
    description: `${PITCH} HoloWire economics: every paid call carries the token buy-and-burn.`,
  },
  {
    path: "/downloads",
    title: "Downloads - Holo",
    description: `${PITCH} Torrent first. Tor mirror. GitHub release fallback.`,
  },
];

const escapeHtml = (value) =>
  value.replaceAll("&", "&amp;").replaceAll("<", "&lt;").replaceAll(">", "&gt;").replaceAll('"', "&quot;");

const { render } = await import(pathToFileURL(resolve(ssrDir, "entry-server.js")).href);
const template = readFileSync(resolve(dist, "index.html"), "utf8");

for (const route of routes) {
  const appHtml = render(route.path);
  let html = template.replace('<div id="root"></div>', `<div id="root">${appHtml}</div>`);
  html = html.replace(/<title>[\s\S]*?<\/title>/, `<title>${escapeHtml(route.title)}</title>`);
  html = html.replace(
    /<meta name="description" content="[^"]*"\s*\/?>/,
    `<meta name="description" content="${escapeHtml(route.description)}" />`,
  );

  if (route.path === "/") {
    writeFileSync(resolve(dist, "index.html"), html);
  } else {
    const segment = route.path.slice(1);
    writeFileSync(resolve(dist, `${segment}.html`), html);
    mkdirSync(resolve(dist, segment), { recursive: true });
    writeFileSync(resolve(dist, segment, "index.html"), html);
  }
}

rmSync(ssrDir, { recursive: true, force: true });
