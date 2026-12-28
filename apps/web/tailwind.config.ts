import type { Config } from "tailwindcss";

export default {
  content: ["./app/**/*.{ts,tsx}", "./components/**/*.{ts,tsx}"],
  theme: {
    extend: {
      fontFamily: {
        display: ["var(--font-display)", "system-ui", "sans-serif"],
        sans: ["var(--font-body)", "system-ui", "sans-serif"],
        mono: ["var(--font-mono)", "ui-monospace", "monospace"],
      },
      colors: {
        // B-X Nexus: Teal, Slate & Off-White (60:30:10)
        paper: { 50: "#F8F7F4", 100: "#F1F0EC", 200: "#E2E8F0" },
        nexus: {
          slate: "#1E293B",
          grey: "#475569",
          teal: "#0D9488",
          "teal-dark": "#0F766E",
          "teal-soft": "#CCFBF1",
          surface: "#F8F7F4",
        },
        // Map legacy pine tokens to B-X Nexus Teal so all existing views stay unified.
        pine: {
          50: "#F0FDFA",
          100: "#CCFBF1",
          600: "#0D9488",
          700: "#0F766E",
          800: "#115E59",
        },
      },
    },
  },
  plugins: [],
} satisfies Config;
