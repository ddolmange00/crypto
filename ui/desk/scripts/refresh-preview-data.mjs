// Regenerates the live-preview data served at "/" by vite.preview.config.mjs:
//   preview-live/progress.json  <- scripts/viz/build_cryptoplan.py --json   (PLAN.md progress, D08-b)
//   preview-live/storage.json   <- crypto-runtime maintain --plan --json + maintain --once --dry-run --json
// Read-only against the repository data: the plan and the dry-run census never write under data/.
import { execFileSync } from 'node:child_process'
import { existsSync, mkdirSync, renameSync, writeFileSync } from 'node:fs'
import { fileURLToPath } from 'node:url'
import path from 'node:path'

const repo = fileURLToPath(new URL('../../../', import.meta.url))
const outDir = fileURLToPath(new URL('../preview-live/', import.meta.url))
mkdirSync(outDir, { recursive: true })

const run = (cmd, args) => execFileSync(cmd, args, { cwd: repo, encoding: 'utf8', maxBuffer: 64 * 1024 * 1024, windowsHide: true })
// crypto-runtime exit 1 = the check ran and found something (refused/stalled job, plan defect): stdout is
// still the full report the screen must show. Exit 2 (no report) and anything else still throw.
const runReport = (cmd, args) => {
  try {
    return run(cmd, args)
  } catch (error) {
    if (error.status === 1 && error.stdout) return error.stdout
    throw error
  }
}
const writeAtomic = (name, text) => {
  const target = path.join(outDir, name)
  writeFileSync(target + '.tmp', text)
  renameSync(target + '.tmp', target)
}

const python = path.join(repo, '.venv-win', 'Scripts', 'python.exe')
run(python, ['scripts/viz/build_cryptoplan.py', '--json', path.join(outDir, 'progress.json')])

// Prefer the release binary (the daily maintenance task runs the same one); fall back to `cargo run`.
const release = path.join(repo, 'rust', 'target', 'release', 'crypto-runtime.exe')
const runtime = existsSync(release)
  ? args => runReport(release, args)
  : args => runReport('cargo', ['run', '--manifest-path', 'rust/Cargo.toml', '-q', '-p', 'crypto-runtime', '--bin', 'crypto-runtime', '--', ...args])
const plan = JSON.parse(runtime(['maintain', '--plan', '--json']))
const once = JSON.parse(runtime(['maintain', '--once', '--dry-run', '--json']))
writeAtomic('storage.json', JSON.stringify({ generated_at: new Date().toISOString(), plan, census: once.census ?? null, maintenance: once }, null, 1))
console.log(`preview data refreshed at ${new Date().toISOString()}`)
