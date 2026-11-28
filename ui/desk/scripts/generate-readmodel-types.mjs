import { readFile, writeFile, mkdir, readdir } from 'node:fs/promises'
import { fileURLToPath } from 'node:url'
import path from 'node:path'

const schemaRoot = fileURLToPath(new URL('../../../rust/crypto-domain/schemas/readmodel/', import.meta.url))
const target = fileURLToPath(new URL('../src/lib/readmodel.generated.ts', import.meta.url))
const files = (await readdir(schemaRoot)).filter(name => name.endsWith('.v1.json')).sort()
if (files.length !== 13) throw new Error('readmodel contract must contain 13 axis schemas')
const output = ['// Generated from crypto-domain schemas; edit the schema and regenerate.', '']
const names = []
for (const filename of files) {
  const schema = JSON.parse(await readFile(path.join(schemaRoot, filename), 'utf8'))
  const axis = filename.slice(0, -'.v1.json'.length)
  const name = `${axis[0].toUpperCase()}${axis.slice(1)}Row`
  names.push([axis, name])
  if (schema.$id !== `readmodel.${axis}.v1` || schema.additionalProperties !== false) throw new Error(`invalid schema: ${filename}`)
  output.push(`export interface ${name} {`)
  for (const [field, specification] of Object.entries(schema.properties)) {
    const kinds = Array.isArray(specification.type) ? specification.type : [specification.type]
    const types = kinds.map(kind => ({ string: 'string', integer: 'number', boolean: 'boolean', null: 'null' })[kind])
    if (types.some(type => !type)) throw new Error(`unsupported schema field ${field}`)
    output.push(`  ${field}${schema.required.includes(field) ? '' : '?'}: ${types.join(' | ')}`)
  }
  output.push('}', '')
}
output.push('export interface ReadmodelRows {', ...names.map(([axis, name]) => `  ${axis}: ${name}`), '}', '')
output.push(`export const AXES = ${JSON.stringify(names.map(([axis]) => axis))} as const`, 'export type Axis = typeof AXES[number]', '')
await mkdir(path.dirname(target), { recursive: true })
const generated = output.join('\n')
if (process.argv.includes('--check')) {
  if (await readFile(target, 'utf8') !== generated) throw new Error('generated readmodel types differ from schemas')
} else await writeFile(target, generated)
