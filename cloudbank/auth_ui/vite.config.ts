import process from 'node:process'
import { defineConfig } from 'vite'
import react from '@vitejs/plugin-react'

const outDir = (process.env.CLOUDBANK_AUTH_UI_OUT_DIR ?? 'dist').trim() || 'dist'

export default defineConfig({
  plugins: [react()],
  server: {
    port: 5174,
    strictPort: true,
  },
  build: {
    outDir,
    emptyOutDir: true,
    sourcemap: false,
  },
})
