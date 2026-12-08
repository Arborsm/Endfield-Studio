import fs from 'node:fs'
import path from 'node:path'
import { fileURLToPath } from 'node:url'
import { defineConfig } from 'vite'
import react from '@vitejs/plugin-react'

const here = path.dirname(fileURLToPath(import.meta.url))

function readStudioAppVersion(): string {
  const versionPy = path.resolve(here, '../../studio/version.py')
  try {
    const content = fs.readFileSync(versionPy, 'utf8')
    const match = content.match(/^\s*APP_VERSION\s*=\s*['"]([^'"]+)['"]/m)
    if (match?.[1]) return match[1].trim()
  } catch {
    // fallback to package.json below
  }
  try {
    const pkg = JSON.parse(fs.readFileSync(path.resolve(here, 'package.json'), 'utf8'))
    if (typeof pkg.version === 'string' && pkg.version.trim()) return pkg.version.trim()
  } catch {
    // ignore
  }
  return '0.0.0'
}

export default defineConfig({
  plugins: [react()],
  define: {
    __APP_VERSION__: JSON.stringify(readStudioAppVersion()),
  },
  clearScreen: false,
  server: {
    port: 3200,
    strictPort: true,
  },
  build: {
    target: 'es2022',
  },
  test: {
    environment: 'node',
  },
})
