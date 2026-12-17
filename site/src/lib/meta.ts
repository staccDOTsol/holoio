export type PageMeta = {
  title: string;
  description: string;
};

export const PAGE_META: Record<string, PageMeta> = {
  "/": {
    title: "Holo",
    description: "Run it. Specialize it.",
  },
  "/run": {
    title: "Run - Holo",
    description: "Run it. Two models. Signed receipts.",
  },
  "/specialize": {
    title: "Specialize - Holo",
    description: "Examples in. An expert out. The base does not change.",
  },
  "/receipt": {
    title: "Receipt - Holo",
    description: "On a successful call: model_sha, input_sha, output_sha, body, slot, signature.",
  },
  "/status": {
    title: "Status - Holo",
    description: "HoloIO-1, HoloIO-2, receipts, models, bench, payments draft, and what is not yet.",
  },
  "/bench": {
    title: "Bench - Holo",
    description: "A finished bench cycle, or Not yet.",
  },
  "/why": {
    title: "Why us - Holo",
    description: "Comparison by axis, HoloIO now, and HoloIO endgame.",
  },
  "/whitepaper": {
    title: "Whitepaper - Holo",
    description: "HoloWire economics: every paid call carries the token buy-and-burn.",
  },
  "/downloads": {
    title: "Downloads - Holo",
    description: "Torrent first. Tor mirror. GitHub release fallback.",
  },
};
