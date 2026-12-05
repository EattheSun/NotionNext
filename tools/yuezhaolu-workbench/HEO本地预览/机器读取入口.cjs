const fs = require('node:fs')
const path = require('node:path')

const template = fs.readFileSync(path.join(__dirname, '机器读取说明.txt'), 'utf8').trimEnd()
const canonicalPath = /^\/[\p{L}\p{N}_-]+(?:[ ｜|]+[\p{L}\p{N}_-]+)*(?:\/[\p{L}\p{N}_-]+(?:[ ｜|]+[\p{L}\p{N}_-]+)*)*$/u

function linkTitle(title) {
  return title
    .replace(/[\r\n\x00-\x1f]+/g, ' ')
    .replace(/(?:https?:\/\/|www\.)[^\s]+/gi, '')
    .replace(/[\\[\]()<>]/g, '\\$&')
    .trim()
}

function renderMachineIndex(site, records, entries) {
  const origin = new URL(site.origin)
  if (origin.protocol !== 'https:' || origin.origin !== site.origin) throw Error('机器入口域名无效')
  const publicPaths = new Map(entries.map(entry => [entry.workId, entry.canonicalPath]))
  const links = records.flatMap(record => {
    if (record.status !== 'Published' || !['Post', 'Page'].includes(record.type)) return []
    const route = publicPaths.get(record.workId)
    if (typeof route !== 'string' || !canonicalPath.test(route) || record.href !== route || typeof record.title !== 'string') return []
    return ['- [' + (linkTitle(record.title) || '原文') + '](' + new URL(route, origin).href + ')']
  })
  const introduction = template.replaceAll('https://yuezhaolu.com', () => origin.origin)
  return introduction + (links.length ? '\n\n## 当前公开文章与页面\n\n' + links.join('\n') : '') + '\n'
}

module.exports = { renderMachineIndex, canonicalPath }
