// Live preview of the desk design mockup (docs/architecture/desk_v3_mockup.html).
// Editing the mockup reloads the page; live data files under ./preview-live are served at "/".
// The plugin below keeps those files current: it reruns scripts/refresh-preview-data.mjs when what they
// summarize changes (PLAN·design docs → progress.json, storage contract·archive manifests → storage.json)
// and every 5 minutes (the disk census drifts without any file edit), so the page's LIVE chip is honest.
import { defineConfig } from 'vite'
import { execFile } from 'node:child_process'
import { existsSync, watch } from 'node:fs'
import { fileURLToPath } from 'node:url'
import path from 'node:path'

const repo = fileURLToPath(new URL('../../', import.meta.url))
const refreshScript = fileURLToPath(new URL('./scripts/refresh-preview-data.mjs', import.meta.url))

// [directory under the repo, file names that matter there (null = every direct child)].
// Directories, not files: an atomic save replaces the file, which ends a watch held on the file itself.
const WATCHED = [
  ['', ['PLAN.md', 'ARCHITECTURE.md', 'STRATEGY.md']],
  ['plan', null],
  ['config/v3', null],
  ['data/archive', ['retention_log.jsonl']],
  ['data/archive/_manifest', null],
]
const CENSUS_EVERY_MS = 5 * 60_000
const SETTLE_MS = 1_500

function livePreviewData() {
  return {
    name: 'crypto-live-preview-data',
    apply: 'serve',
    configureServer(server) {
      const log = server.config.logger
      let running = false
      let queued = null
      let settle = null
      const refresh = reason => {
        if (running) { queued = reason; return }
        running = true
        execFile(process.execPath, [refreshScript], { cwd: repo, windowsHide: true, timeout: 10 * 60_000 }, (error, stdout, stderr) => {
          running = false
          if (error) {
            const last = String(stderr || error.message).trim().split('\n').pop()
            log.error(`[live-data] refresh FAILED (${reason}): ${last}`, { timestamp: true })
          } else {
            log.info(`[live-data] ${String(stdout).trim()} (${reason})`, { timestamp: true })
          }
          if (queued) { const next = queued; queued = null; refresh(next) }
        })
      }
      const watchers = []
      for (const [dir, names] of WATCHED) {
        const abs = path.join(repo, dir)
        if (!existsSync(abs)) { log.warn(`[live-data] not watched (missing): ${dir}`, { timestamp: true }); continue }
        const watcher = watch(abs, (_event, file) => {
          if (names && !names.includes(String(file))) return
          clearTimeout(settle)
          settle = setTimeout(() => refresh(`${dir ? dir + '/' : ''}${file}`), SETTLE_MS)
        })
        watcher.on('error', error => log.warn(`[live-data] watcher ${dir || '.'}: ${error.message}`, { timestamp: true }))
        watchers.push(watcher)
      }
      const census = setInterval(() => refresh('5-minute census'), CENSUS_EVERY_MS)
      refresh('server start')
      server.httpServer?.once('close', () => {
        clearInterval(census)
        clearTimeout(settle)
        for (const watcher of watchers) watcher.close()
      })
    },
  }
}

export default defineConfig({
  root: fileURLToPath(new URL('../../docs/architecture', import.meta.url)),
  publicDir: fileURLToPath(new URL('./preview-live', import.meta.url)),
  cacheDir: fileURLToPath(new URL('./node_modules/.vite', import.meta.url)),
  plugins: [livePreviewData()],
  server: {
    host: '127.0.0.1',
    port: 5180,
    strictPort: true,
    open: '/desk_v3_mockup.html',
  },
})
