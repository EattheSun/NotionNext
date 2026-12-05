import { readFileSync } from 'node:fs'
import { join } from 'node:path'

export function readActiveRelease(stateDirectory = process.env.YUEZHAOLU_PUBLIC_RELEASE_STATE) {
  if (!stateDirectory) throw new Error('公开选集运行目录缺失')
  const state = JSON.parse(readFileSync(join(stateDirectory, 'verified.json'), 'utf8'))
  if (!/^heo-[a-z0-9_]+$/.test(state.slot) || state.receipt?.verified !== true) {
    throw new Error('公开选集回执无效')
  }

  const bundle = join(stateDirectory, state.slot, 'bundle')
  const manifest = JSON.parse(readFileSync(join(bundle, 'manifest.json'), 'utf8'))
  if (manifest.scope !== 'isolated-publication' ||
      !/^[0-9a-f]{64}$/.test(manifest.releaseId) ||
      manifest.releaseId !== state.receipt.releaseId) {
    throw new Error('公开选集清单与回执不一致')
  }
  return { bundle, manifest }
}

export function readPublicSnapshot() {
  const { bundle, manifest } = readActiveRelease()
  const records = JSON.parse(readFileSync(join(bundle, 'lib/db/confirmed.json'), 'utf8'))
  return { records, site: manifest.site, notice: manifest.site.notice, releaseId: manifest.releaseId }
}
