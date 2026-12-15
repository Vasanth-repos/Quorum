/** @type {import('tailwindcss').Config} */
export default {
  content: ['./index.html', './src/**/*.{ts,tsx}'],
  theme: {
    extend: {
      colors: {
        quorum: {
          navy: '#0F2342',
          navyHover: '#17325C',
          navySoft: '#EEF2F8',
          gold: '#B08A3C',
          goldSoft: '#FAF5E8',
          goldBorder: '#E5D3A3',
          canvas: '#F7F8FB',
          surface: '#FFFFFF',
          border: '#E2E7EF',
          ink: '#0F172A',
          muted: '#526075',
        },
      },
    },
  },
  plugins: [],
};
