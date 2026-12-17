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
    description: "A real one has three separate fields: paid, check, slot.",
  },
  "/status": {
    title: "Status - Holo",
    description: "HoloIO-1, HoloIO-2, receipts, audits, retrain, listing, coin, aichat.fyi.",
  },
};
