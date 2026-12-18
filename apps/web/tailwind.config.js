/** @type {import('tailwindcss').Config} */
export default {
  darkMode: 'class',
  content: ['./index.html', './src/**/*.{ts,tsx}'],
  theme: {
    extend: {
      fontFamily: {
        sans: ['Inter', 'ui-sans-serif', 'system-ui', '-apple-system', 'BlinkMacSystemFont', 'Segoe UI', 'sans-serif'],
        auth: ['Montserrat', 'Arial', 'sans-serif'],
      },
      colors: {
        quorum: {
          brand: 'rgb(var(--q-brand) / <alpha-value>)',
          navy: 'rgb(var(--q-navy) / <alpha-value>)',
          navyHover: 'rgb(var(--q-navy-hover) / <alpha-value>)',
          navySoft: 'rgb(var(--q-navy-soft) / <alpha-value>)',
          blue: 'rgb(var(--q-blue) / <alpha-value>)',
          blueHover: 'rgb(var(--q-blue-hover) / <alpha-value>)',
          blueSoft: 'rgb(var(--q-blue-soft) / <alpha-value>)',
          gold: 'rgb(var(--q-gold) / <alpha-value>)',
          goldSoft: 'rgb(var(--q-gold-soft) / <alpha-value>)',
          goldBorder: 'rgb(var(--q-gold-border) / <alpha-value>)',
          canvas: 'rgb(var(--q-canvas) / <alpha-value>)',
          surface: 'rgb(var(--q-surface) / <alpha-value>)',
          elevated: 'rgb(var(--q-elevated) / <alpha-value>)',
          border: 'rgb(var(--q-border) / <alpha-value>)',
          ink: 'rgb(var(--q-ink) / <alpha-value>)',
          muted: 'rgb(var(--q-muted) / <alpha-value>)',
        },
      },
      boxShadow: {
        soft: '0 1px 2px 0 rgb(15 23 42 / 0.04), 0 4px 16px -4px rgb(15 23 42 / 0.06)',
        card: '0 1px 3px 0 rgb(15 23 42 / 0.05), 0 1px 2px -1px rgb(15 23 42 / 0.04)',
      },
    },
  },
  plugins: [],
};
