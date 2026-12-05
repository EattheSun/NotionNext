import { createReadStream, statSync } from 'node:fs'
import { join } from 'node:path'
import { pipeline } from 'node:stream/promises'
import { readActiveRelease } from '@/lib/db/PublicRelease.server'

const contentTypes = {
  'rss/feed.xml': 'application/rss+xml; charset=utf-8',
  'rss/atom.xml': 'application/atom+xml; charset=utf-8',
  'rss/feed.json': 'application/feed+json; charset=utf-8',
  'llms.txt': 'text/plain; charset=utf-8'
}
const imageTypes = {
  png: 'image/png',
  jpg: 'image/jpeg',
  jpeg: 'image/jpeg',
  webp: 'image/webp',
  gif: 'image/gif'
}

export default async function publicResource(req, res) {
  res.setHeader('Cache-Control', 'no-store')
  if (req.method !== 'GET' && req.method !== 'HEAD') {
    res.setHeader('Allow', 'GET, HEAD')
    return res.status(405).end()
  }
  const parts = req.query.resource
  if (!Array.isArray(parts) || !parts.every(part => /^[a-zA-Z0-9.-]+$/.test(part))) {
    return res.status(404).end()
  }

  const relative = parts.join('/')
  const image = /^media\/[a-f0-9]{64}\.(png|jpe?g|webp|gif)$/.exec(relative)
  const mime = image ? imageTypes[image[1]] : Object.hasOwn(contentTypes, relative) && contentTypes[relative]
  if (!mime) return res.status(404).end()

  let filename, size, releaseId
  try {
    const { bundle, manifest } = readActiveRelease()
    releaseId = manifest.releaseId
    if (image && !manifest.media.some(asset => asset.name === '/' + relative)) {
      return res.status(404).end()
    }
    filename = join(bundle, 'public', relative)
    size = statSync(filename).size
  } catch {
    return res.status(503).end()
  }

  res.setHeader('X-Yuezhaolu-Release', releaseId)
  res.setHeader('X-Content-Type-Options', 'nosniff')
  res.setHeader('Content-Type', mime)
  res.setHeader('Content-Length', size)
  if (req.method === 'HEAD') return res.status(200).end()
  await pipeline(createReadStream(filename), res)
}

export const config = { api: { responseLimit: false } }
