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
    description: "Run a node. One machine. It serves HoloIO-1.",
  },
  "/specialize": {
    title: "Specialize - Holo",
    description: "Examples in. An expert out. The base does not change.",
  },
  "/receipt": {
    title: "Receipt - Holo",
    description: "On a successful HoloIO-1 call: model hash, input hash, output hash, body hash, finalized slot, Ed25519 signature, scheme hr1.",
  },
  "/status": {
    title: "Status - Holo",
    description: "HoloIO-1 served, receipt on success, key on Solana, HoloIO-2, and what is not yet.",
  },
  "/bench": {
    title: "Bench - Holo",
    description: "A finished bench cycle, or Not yet.",
  },
};
