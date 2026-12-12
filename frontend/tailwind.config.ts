import type { Config } from "tailwindcss";

export default {
  darkMode: "class",
  content: ["./src/**/*.{js,ts,jsx,tsx,mdx}"],
  theme: {
    extend: {
      colors: {
        brand: {
          DEFAULT: "#5b5bf6",
          50: "#f1f1ff",
          100: "#e4e4ff",
          200: "#cdccff",
          300: "#aaa6ff",
          400: "#8a7dff",
          500: "#6d5bf8",
          600: "#5b3fee",
          700: "#4c30d2",
          800: "#3f29aa",
          900: "#362886",
          950: "#0b0a24",
        },
        canvas: "#F5F6FB",
        ink: "#070814",
      },
      fontFamily: {
        sans: ["var(--font-geist)", "ui-sans-serif", "system-ui", "sans-serif"],
        mono: ["var(--font-geist-mono)", "ui-monospace", "monospace"],
      },
      boxShadow: {
        glow: "0 0 0 1px rgba(109,91,248,.12), 0 8px 30px -6px rgba(109,91,248,.45)",
        "glow-lg": "0 0 0 1px rgba(109,91,248,.18), 0 20px 60px -12px rgba(109,91,248,.55)",
        soft: "0 1px 2px rgba(15,23,42,.04), 0 12px 32px -16px rgba(15,23,42,.18)",
      },
      keyframes: {
        "fade-up": {
          from: { opacity: "0", transform: "translateY(14px)" },
          to: { opacity: "1", transform: "translateY(0)" },
        },
        "fade-in": { from: { opacity: "0" }, to: { opacity: "1" } },
        "scale-in": {
          from: { opacity: "0", transform: "scale(.96) translateY(6px)" },
          to: { opacity: "1", transform: "scale(1) translateY(0)" },
        },
        float: {
          "0%, 100%": { transform: "translateY(0)" },
          "50%": { transform: "translateY(-12px)" },
        },
        aurora: {
          "0%, 100%": { transform: "translate(0, 0) scale(1)" },
          "33%": { transform: "translate(6%, -8%) scale(1.12)" },
          "66%": { transform: "translate(-5%, 6%) scale(.94)" },
        },
        "gradient-x": {
          "0%, 100%": { backgroundPosition: "0% 50%" },
          "50%": { backgroundPosition: "100% 50%" },
        },
        shimmer: {
          from: { backgroundPosition: "-200% 0" },
          to: { backgroundPosition: "200% 0" },
        },
        flow: { to: { strokeDashoffset: "-48" } },
        "pulse-ring": {
          "0%": { transform: "scale(.8)", opacity: ".7" },
          "100%": { transform: "scale(2.4)", opacity: "0" },
        },
        "slide-in-left": {
          from: { opacity: "0", transform: "translateX(-10px)" },
          to: { opacity: "1", transform: "translateX(0)" },
        },
        "letter-rise": {
          "0%": { opacity: "0", transform: "translateY(0.6em) rotateX(-70deg)", filter: "blur(6px)" },
          "100%": { opacity: "1", transform: "translateY(0) rotateX(0)", filter: "blur(0)" },
        },
        "loader-bar": {
          "0%": { transform: "translateX(-100%)" },
          "100%": { transform: "translateX(250%)" },
        },
      },
      animation: {
        "fade-up": "fade-up .55s cubic-bezier(.22,1,.36,1) both",
        "fade-in": "fade-in .4s ease-out both",
        "scale-in": "scale-in .32s cubic-bezier(.22,1,.36,1) both",
        float: "float 6s ease-in-out infinite",
        "float-slow": "float 9s ease-in-out infinite",
        aurora: "aurora 18s ease-in-out infinite",
        "aurora-slow": "aurora 26s ease-in-out infinite reverse",
        "gradient-x": "gradient-x 8s ease infinite",
        shimmer: "shimmer 2.2s linear infinite",
        flow: "flow 1.6s linear infinite",
        "spin-slow": "spin 40s linear infinite",
        "spin-slower": "spin 70s linear infinite reverse",
        "pulse-ring": "pulse-ring 2.4s cubic-bezier(.2,.6,.4,1) infinite",
        "slide-in-left": "slide-in-left .4s cubic-bezier(.22,1,.36,1) both",
        "letter-rise": "letter-rise .7s cubic-bezier(.22,1,.36,1) both",
        "loader-bar": "loader-bar 1.4s cubic-bezier(.4,0,.2,1) infinite",
      },
    },
  },
  plugins: [],
} satisfies Config;
