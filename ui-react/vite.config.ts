/// <reference types="vitest/config" />
import react from '@vitejs/plugin-react'
import { readFileSync } from 'node:fs'
import { defineConfig } from 'vite'

// The version Tauri stamps on the installer, shown in About.
const { version } = JSON.parse(readFileSync(new URL('../src-tauri/tauri.conf.json', import.meta.url), 'utf8'))

// https://vite.dev/config/
export default defineConfig({
  plugins: [react()],
  define: { __SONARA_VERSION__: JSON.stringify(version) },

  // Clear the terminal on each dev server start
  clearScreen: false,

  // Tauri expects a fixed port for the dev server
  server: {
    port: 1420,
    strictPort: true,
  },

  // Use relative paths so the built assets load from file:// or custom scheme
  base: './',

  build: {
    outDir: 'dist',
    // Tauri targets modern engines
    target: ['es2021', 'chrome100', 'safari15'],
    // Don't inline assets since WebKitGTK may handle them differently
    assetsInlineLimit: 0,
  },

  test: {
    globals: true,
    environment: 'jsdom',
    setupFiles: './src/test/setup.ts',
  },
})
