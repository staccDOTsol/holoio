import type { Config } from "tailwindcss";

export default {
  content: ["./index.html", "./src/**/*.{ts,tsx}"],
  theme: {
    spacing: {
      0: "0px",
      1: "4px",
      2: "8px",
      3: "12px",
      4: "16px",
      6: "24px",
      8: "32px",
      12: "48px",
      16: "64px",
      px: "1px",
    },
    extend: {
      colors: {
        bg: "var(--bg)",
        elevated: "var(--elevated)",
        subtle: "var(--subtle)",
        text: "var(--text)",
        muted: "var(--muted)",
        faint: "var(--faint)",
        border: "var(--border)",
        "border-strong": "var(--border-strong)",
        accent: "var(--accent)",
        ink: "var(--ink)",
        ok: "var(--ok)",
        warn: "var(--warn)",
        bad: "var(--bad)",
      },
      fontFamily: {
        sans: ["var(--font-sans)"],
        mono: ["var(--font-mono)"],
      },
      fontSize: {
        hero: ["clamp(3rem, 7.5vw, 5rem)", { lineHeight: "1.02", letterSpacing: "-0.03em", fontWeight: "600" }],
        body: ["1.0625rem", { lineHeight: "1.5" }],
        meta: ["0.875rem", { lineHeight: "1.5" }],
      },
      borderRadius: {
        control: "8px",
        panel: "16px",
        card: "24px",
        pill: "9999px",
      },
    },
  },
  plugins: [],
} satisfies Config;
