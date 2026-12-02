import type { Config } from "tailwindcss";

const config: Config = {
  content: ["./src/**/*.{ts,tsx}"],
  theme: {
    extend: {
      colors: {
        // Status tokens: F22's backup banner and F13's threshold badges use these.
        success: { DEFAULT: "#15803d", foreground: "#f0fdf4" },
        warning: { DEFAULT: "#b45309", foreground: "#fffbeb" },
        danger: { DEFAULT: "#b91c1c", foreground: "#fef2f2" },
        surface: "#ffffff",
        muted: "#f4f4f5",
      },
      fontFamily: {
        sans: ["var(--font-sans)", "system-ui", "sans-serif"],
      },
    },
  },
  plugins: [],
};

export default config;
