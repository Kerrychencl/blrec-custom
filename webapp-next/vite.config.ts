import { defineConfig } from 'vite';
import react from '@vitejs/plugin-react';
import tailwindcss from '@tailwindcss/vite';

const apiKey = process.env.BLREC_API_KEY;
const proxyHeaders = apiKey ? { 'x-api-key': apiKey } : undefined;

export default defineConfig({
  base: './',
  plugins: [react(), tailwindcss()],
  server: {
    port: 4200,
    proxy: {
      '/api': {
        target: 'http://127.0.0.1:2233',
        changeOrigin: true,
        headers: proxyHeaders,
      },
      '/ws': {
        target: 'ws://127.0.0.1:2233',
        ws: true,
        headers: proxyHeaders,
      },
    },
  },
  build: {
    outDir: '../src/blrec/data/webapp',
    emptyOutDir: true,
    sourcemap: false,
    target: 'es2022',
  },
});
