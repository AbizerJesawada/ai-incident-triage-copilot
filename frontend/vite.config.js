import react from '@vitejs/plugin-react'
import { defineConfig } from 'vite'

// https://vite.dev/config/
export default defineConfig({
  plugins: [react()],
  server: {
    // The default file watcher fails when the project is opened over a
    // Windows UNC path (for example \\wsl.localhost\...). Set
    // VITE_USE_POLLING=1 to use polling in that setup.
    watch: process.env.VITE_USE_POLLING === "1"
      ? { usePolling: true, interval: 300 }
      : undefined,
  },
})
