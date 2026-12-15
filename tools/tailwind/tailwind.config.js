module.exports = Object.assign({
      darkMode: "class",
      theme: {
        extend: {
          colors: {
            "on-tertiary-fixed-variant": "#604100",
            "surface-container-highest": "#333539",
            "inverse-surface": "#e2e2e8",
            "surface-container-low": "#1a1c20",
            "surface-container-high": "#282a2e",
            "on-primary": "#00373a",
            "secondary-fixed-dim": "#9bcbff",
            "primary-container": "#00f2fe",
            "tertiary-fixed": "#ffdeac",
            "surface-container-lowest": "#0c0e12",
            "tertiary": "#fff5ec",
            "background": "#08090d",
            "on-primary-fixed": "#002022",
            "surface-bright": "#37393e",
            "on-error-container": "#ffdad6",
            "on-tertiary-fixed": "#281900",
            "surface-dim": "#111317",
            "on-primary-fixed-variant": "#004f53",
            "on-tertiary-container": "#805800",
            "secondary-fixed": "#d0e4ff",
            "secondary-container": "#3196e6",
            "on-secondary-fixed-variant": "#004a7a",
            "on-tertiary": "#432c00",
            "error": "#ffb4ab",
            "on-surface": "#e2e2e8",
            "tertiary-fixed-dim": "#ffba38",
            "on-secondary-fixed": "#001d34",
            "primary": "#e0fdff",
            "surface-container": "#1e2024",
            "on-primary-container": "#006a70",
            "surface-variant": "#333539",
            "outline": "#849495",
            "secondary": "#9bcbff",
            "outline-variant": "#3a494b",
            "primary-fixed": "#6ff6ff",
            "on-secondary": "#003256",
            "primary-fixed-dim": "#00dce6",
            "inverse-on-surface": "#2f3035",
            "on-secondary-container": "#002c4b",
            "surface-tint": "#00dce6",
            "surface": "#0d0e13",
            "on-background": "#e2e2e8",
            "error-container": "#93000a",
            "inverse-primary": "#00696f",
            "on-error": "#690005",
            "on-surface-variant": "#b9cacb",
            "tertiary-container": "#ffd491"
          },
          borderRadius: {
            DEFAULT: "0.25rem",
            lg: "0.5rem",
            xl: "0.75rem",
            full: "9999px"
          },
          spacing: {
            gutter: "0.625rem",
            "space-lg": "0.875rem",
            "margin-desktop": "1.25rem",
            "gutter-desktop": "0.875rem",
            "space-md": "0.625rem",
            margin: "0.875rem",
            "space-sm": "0.4rem",
            "space-xs": "0.25rem",
            "space-xl": "1.25rem"
          },
          fontFamily: {
            "headline-sm": ["Be Vietnam Pro", "Plus Jakarta Sans", "sans-serif"],
            "headline-md": ["Be Vietnam Pro", "Plus Jakarta Sans", "sans-serif"],
            "headline-lg": ["Be Vietnam Pro", "Plus Jakarta Sans", "sans-serif"],
            "label-lg": ["Be Vietnam Pro", "Plus Jakarta Sans", "sans-serif"],
            "label-md": ["Be Vietnam Pro", "Plus Jakarta Sans", "sans-serif"],
            "label-sm": ["Be Vietnam Pro", "Plus Jakarta Sans", "sans-serif"],
            "body-sm": ["Be Vietnam Pro", "Plus Jakarta Sans", "sans-serif"],
            "body-md": ["Be Vietnam Pro", "Plus Jakarta Sans", "sans-serif"],
            "body-lg": ["Be Vietnam Pro", "Plus Jakarta Sans", "sans-serif"],
            "mono": ["JetBrains Mono", "monospace"]
          },
          fontSize: {
            "headline-sm": ["13.5px", { lineHeight: "18px", fontWeight: "600" }],
            "headline-md": ["15.5px", { lineHeight: "21px", letterSpacing: "-0.01em", fontWeight: "600" }],
            "headline-lg": ["18px", { lineHeight: "24px", letterSpacing: "-0.015em", fontWeight: "700" }],
            "label-lg": ["13px", { lineHeight: "17px", fontWeight: "600" }],
            "label-md": ["11.5px", { lineHeight: "15px", fontWeight: "500" }],
            "label-sm": ["10.5px", { lineHeight: "14px", fontWeight: "500" }],
            "body-sm": ["11px", { lineHeight: "15px", fontWeight: "400" }],
            "body-md": ["12px", { lineHeight: "17px", fontWeight: "400" }],
            "body-lg": ["13px", { lineHeight: "19px", fontWeight: "400" }]
          }
        }
      }
    }, {
  content: ['index.html','js/app.js','js/standalone_player.js'].map(p => require('path').join(__dirname, '../../web', p)),
  plugins: [require('@tailwindcss/forms'), require('@tailwindcss/container-queries')]
});
