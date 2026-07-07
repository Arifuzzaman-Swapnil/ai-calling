/** @type {import('tailwindcss').Config} */
export default {
  content: ["./index.html", "./src/**/*.{ts,tsx}"],
  theme: {
    extend: {
      colors: {
        // ── Premium dark surface scale (near-black → elevated) ──
        base: "#0A0A0B", // page background
        surface: "#131317", // cards / panels
        raised: "#1A1A1F", // hover / nested surfaces
        overlay: "#1F1F26", // modals / popovers
        line: "#26262B", // hairline borders
        "line-strong": "#34343B", // stronger dividers / inputs

        // ── Text ──
        ink: "#E7E7EA", // primary text
        muted: "#9A9AA5", // secondary text
        faint: "#6E6E78", // tertiary / placeholder

        // ── Azure accent (keeps brand identity) ──
        accent: {
          DEFAULT: "#3B82F6",
          hover: "#2563EB",
          soft: "#172554", // tinted background for chips/active states
          fg: "#FFFFFF",
        },
        // Brand alias kept for any lingering references → remapped to the azure scale.
        brand: {
          50: "#eff6ff",
          100: "#dbeafe",
          500: "#3B82F6",
          600: "#2563EB",
          700: "#1d4ed8",
          900: "#0b1220",
        },

        // ── Semantic (tuned for dark) ──
        success: "#34D399",
        warning: "#FBBF24",
        danger: "#F87171",
        info: "#60A5FA",
      },
      fontFamily: {
        sans: ["Inter", "system-ui", "Segoe UI", "sans-serif"],
      },
      boxShadow: {
        // soft elevation on dark + a faint top inner highlight for the "glass" feel
        card: "0 1px 2px rgba(0,0,0,.4), 0 8px 24px -12px rgba(0,0,0,.6)",
        pop: "0 12px 40px -8px rgba(0,0,0,.7)",
        glow: "0 0 0 1px rgba(59,130,246,.35), 0 8px 30px -10px rgba(59,130,246,.45)",
      },
      backgroundImage: {
        "accent-grad": "linear-gradient(135deg, #3B82F6 0%, #2563EB 100%)",
        "surface-grad": "linear-gradient(180deg, rgba(255,255,255,.03) 0%, rgba(255,255,255,0) 100%)",
        "sidebar-grad": "radial-gradient(120% 60% at 0% 0%, rgba(59,130,246,.10) 0%, rgba(10,10,11,0) 60%)",
      },
      keyframes: {
        "fade-in": { "0%": { opacity: 0, transform: "translateY(4px)" }, "100%": { opacity: 1, transform: "translateY(0)" } },
        shimmer: { "100%": { transform: "translateX(100%)" } },
      },
      animation: {
        "fade-in": "fade-in .18s ease-out",
      },
    },
  },
  plugins: [],
};
