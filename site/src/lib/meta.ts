import { PITCH_LINE } from "@/lib/pitch";

export type PageMeta = {
  title: string;
  description: string;
};

export const PAGE_META: Record<string, PageMeta> = {
  "/": {
    title: "Holo",
    description: PITCH_LINE,
  },
  "/run": {
    title: "Run - Holo",
    description: `${PITCH_LINE} Run it. Two models. Signed receipts.`,
  },
  "/specialize": {
    title: "Specialize - Holo",
    description: `${PITCH_LINE} Examples in. An expert out. The base does not change.`,
  },
  "/receipt": {
    title: "Receipt - Holo",
    description: `${PITCH_LINE} On a successful call: model_sha, input_sha, output_sha, body, slot, signature.`,
  },
  "/status": {
    title: "Status - Holo",
    description: `${PITCH_LINE} HoloIO-1, HoloIO-2, receipts, models, bench, payments, and what is not yet.`,
  },
  "/bench": {
    title: "Bench - Holo",
    description: `${PITCH_LINE} A finished bench cycle, or Not yet.`,
  },
  "/why": {
    title: "Why us - Holo",
    description: `${PITCH_LINE} Comparison by axis, HoloIO now, and HoloIO endgame.`,
  },
  "/whitepaper": {
    title: "Whitepaper - Holo",
    description: `${PITCH_LINE} HoloWire economics: every paid call carries the token buy-and-burn.`,
  },
  "/downloads": {
    title: "Downloads - Holo",
    description: `${PITCH_LINE} Torrent first. Tor mirror. GitHub release fallback.`,
  },
};
