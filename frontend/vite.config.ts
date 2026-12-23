import react from '@vitejs/plugin-react'
import { defineConfig } from 'vite'

// The dashboard talks to the backend at http://127.0.0.1:8000 by default.
// During development it can also be pointed at a paired phone's backend; the
// URL is configurable from the login screen, so no proxy is required.
export default defineConfig({
  plugins: [react()],
  server: {
    port: 5173,
    strictPort: true,
  },
  build: {
    outDir: 'dist',
    sourcemap: false,
  },
})
