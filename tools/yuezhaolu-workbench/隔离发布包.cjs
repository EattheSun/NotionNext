/* 本机隔离发布生成器。输入须显式选择不可变快照。 */
const crypto = require('node:crypto')
const fs = require('node:fs')
const path = require('node:path')
const { pathToFileURL } = require('node:url')

const scope = 'isolated-publication'
const uuid = /^[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}$/
const sha = /^[a-f0-9]{64}$/
const kinds = { '.png': 'image/png', '.jpg': 'image/jpeg', '.jpeg': 'image/jpeg', '.webp': 'image/webp', '.gif': 'image/gif' }
const topLevel = new Set(['api', '_next', 'workbench', 'preview', 'preview-media', 'media', 'rss', 'search', 'archive', 'category', 'tag', 'subscribe', 'sitemap.xml', 'robots.txt'])
const htmlTags = new Set('p h1 h2 h3 h4 h5 h6 strong em u del blockquote ul ol li hr br pre code table thead tbody tr th td a img'.split(' '))
const escape = value => String(value).replace(/[&<>"']/g, char => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'})[char])
const digest = bytes => crypto.createHash('sha256').update(bytes).digest('hex')

function validRoute(route) {
  if (typeof route !== 'string' || !/^\/[a-zA-Z0-9-]+(?:\/[a-zA-Z0-9-]+)*$/.test(route) || topLevel.has(route.split('/')[1].toLowerCase())) {
    throw Error('非法或保留的文章路径')
  }
  return route
}

function safeFile(root, source) {
  if (typeof source !== 'string' || !/^assets\/articles\/[A-Za-z0-9._/-]+$/.test(source)) throw Error('非法附件路径')
  const segments = source.split('/')
  if (segments.some(part => ['', '..', '.'].includes(part))) throw Error('非法附件路径段')
  let target = fs.realpathSync(root)
  for (const segment of segments) {
    target = path.join(target, segment)
    if (fs.lstatSync(target).isSymbolicLink()) throw Error('附件路径包含符号链接')
  }
  if (!fs.statSync(target).isFile()) throw Error('附件不是文件')
  return target
}

function matchesImage(bytes, ext) {
  const ascii = (start, end) => bytes.toString('ascii', start, end)
  if (ext === '.png') return bytes.subarray(0, 8).equals(Buffer.from('89504e470d0a1a0a', 'hex'))
  if (ext === '.webp') return ascii(0, 4) === 'RIFF' && ascii(8, 12) === 'WEBP'
  if (ext === '.gif') return ['GIF87a', 'GIF89a'].includes(ascii(0, 6))
  return bytes[0] === 255 && bytes[1] === 216 && bytes[2] === 255
}

function markdownToHtml(body, media, marked, parseFragment) {
  function safe(node) {
    if (node.nodeName === '#text') return escape(node.value)
    const tag = node.tagName
    const children = () => (node.childNodes || []).map(safe).join('')
    if (!tag) return children()
    if (!htmlTags.has(tag)) return ''
    const attribute = name => node.attrs?.find(item => item.name === name)?.value || ''
    if (tag === 'img') {
      const source = media.get(attribute('src'))
      if (!source) throw Error('正文引用了未在所选清单中的配图')
      return '<img src="' + source + '" alt="' + escape(attribute('alt')) + '">'
    }
    if (tag === 'a') {
      const href = attribute('href')
      if (href.startsWith('#')) return '<a href="' + escape(href) + '">' + children() + '</a>'
      if (/^https?:\/\//i.test(href)) {
        let url
        try { url = new URL(href) } catch {}
        if (url && !url.username && !url.password && !['localhost', '127.0.0.1', '[::1]'].includes(url.hostname)) {
          return '<a href="' + escape(url.href) + '" rel="noopener noreferrer">' + children() + '</a>'
        }
      }
      return children()
    }
    if (tag === 'br' || tag === 'hr') return '<' + tag + '>'
    if (tag === 'ol' && /^\d{1,9}$/.test(attribute('start'))) return '<ol start="' + attribute('start') + '">' + children() + '</ol>'
    return '<' + tag + '>' + children() + '</' + tag + '>'
  }
  const fragment = parseFragment(marked.parse(body, { breaks: true }))
  const text = node => node.nodeName === '#text' ? node.value : htmlTags.has(node.tagName) || !node.tagName ? (node.childNodes || []).map(text).join(' ') : ''
  return { localHtml: '<div class="yuezhao-article">' + safe(fragment) + '</div>', searchText: text(fragment).replace(/\s+/g, ' ').trim() }
}

function feeds(records, site) {
  const posts = records.filter(record => record.type === 'Post')
  const absolute = suffix => new URL(suffix, site.origin).href
  const feedDate = posts.map(post => post.lastEditedDate).sort().at(-1) || '1970-01-01T00:00:00.000Z'
  const feedBody = post => post.localHtml.replace(/src="\/media\//g, 'src="' + new URL('/media/', site.origin).href)
  const xml = '<?xml version="1.0" encoding="UTF-8"?>'
  const rss = xml + '<rss version="2.0"><channel><title>' + escape(site.title) + '</title><link>' + absolute('/') + '</link><description>' + escape(site.description) + '</description>' +
    posts.map(post => '<item><title>' + escape(post.title) + '</title><link>' + absolute(post.href) + '</link><guid isPermaLink="false">' + escape(post.feedId) + '</guid><pubDate>' + new Date(post.publishDate).toUTCString() + '</pubDate><description>' + escape(feedBody(post)) + '</description></item>').join('') + '</channel></rss>'
  const atom = xml + '<feed xmlns="http://www.w3.org/2005/Atom"><id>' + absolute('/') + '</id><title>' + escape(site.title) + '</title><updated>' + feedDate + '</updated><author><name>' + escape(site.author) + '</name></author>' +
    posts.map(post => '<entry><id>' + escape(post.feedId) + '</id><title>' + escape(post.title) + '</title><updated>' + post.lastEditedDate + '</updated><link href="' + absolute(post.href) + '"/><content type="html">' + escape(feedBody(post)) + '</content></entry>').join('') + '</feed>'
  const json = { version: 'https://jsonfeed.org/version/1.1', title: site.title, home_page_url: absolute('/'), feed_url: absolute('/rss/feed.json'),
    items: posts.map(post => ({ id: post.feedId, url: absolute(post.href), title: post.title, date_published: post.publishDate, date_modified: post.lastEditedDate, content_html: feedBody(post) })) }
  return { rss, atom, json }
}

function buildPublication(input, mediaRoot, { marked, parseFragment }) {
  if (input.schemaVersion !== 1 || input.scope !== scope || !Array.isArray(input.items) || typeof input.rendererVersion !== 'string' || !input.rendererVersion) throw Error('隔离发布清单版本或范围不匹配')
  const origin = new URL(input.site.origin)
  if (origin.protocol !== 'https:' || origin.username || origin.password || input.site.origin !== origin.origin) throw Error('官网域名必须为规范 HTTPS 来源')
  const site = { origin: origin.origin, title: String(input.site.title), description: String(input.site.description), author: String(input.site.author) }
  const routes = new Set()
  const feedIds = new Set()
  const works = new Set()
  const assets = new Map()
  const usedImages = new Set()
  const entries = []
  const records = input.items.map(item => {
    const snapshot = item.snapshot
    const article = snapshot.articles?.[0]
    if (snapshot.scope !== 'local-preview' || snapshot.schemaVersion !== 1 || snapshot.articles?.length !== 1 ||
        !uuid.test(item.workId) || article?.id !== item.workId || !sha.test(item.previewVersion) || snapshot.version !== item.previewVersion ||
        works.has(item.workId) || !uuid.test(item.legacyId)) throw Error('选择的作品或快照无效')
    works.add(item.workId)
    if (!Array.isArray(item.aliases) || !Array.isArray(item.tags) || !Array.isArray(article.attachments)) throw Error('附件、别名或标签无效')
    const href = validRoute(item.canonicalPath)
    const aliases = [...new Set([...item.aliases, '/article/' + item.legacyId, '/article/' + item.legacyId.replaceAll('-', '')])].map(validRoute).sort()
    for (const route of [href, ...aliases]) {
      if (routes.has(route.toLowerCase())) throw Error('文章路径冲突')
      routes.add(route.toLowerCase())
    }
    if (typeof item.feedId !== 'string' || !item.feedId || feedIds.has(item.feedId)) throw Error('订阅身份缺失或重复')
    feedIds.add(item.feedId)
    const media = new Map()
    for (const attachment of article.attachments) {
      const source = safeFile(mediaRoot, attachment.source)
      const ext = path.extname(source).toLowerCase()
      const bytes = fs.readFileSync(source)
      if (!kinds[ext] || bytes.length > 20 * 1024 * 1024 || !matchesImage(bytes, ext) || digest(bytes) !== attachment.sha256) throw Error('媒体类型或摘要有误')
      const target = '/media/' + attachment.sha256 + ext
      media.set(attachment.source, target)
      assets.set(target, bytes)
    }
    const rendered = markdownToHtml(article.body, media, marked, parseFragment)
    const cover = item.cover ? media.get(item.cover) : ''
    if (item.cover && !cover) throw Error('封面不在所选附件中')
    if (cover) usedImages.add(cover)
    for (const match of rendered.localHtml.matchAll(/<img src="([^"]+)"/g)) usedImages.add(match[1])
    const publishDate = new Date(item.publishDate).toISOString()
    const lastEditedDate = new Date(item.lastEditedDate).toISOString()
    if (!['Post', 'Page'].includes(item.type)) throw Error('文章类型无效')
    entries.push({ workId: item.workId, previewVersion: item.previewVersion, canonicalPath: href, aliases, feedId: item.feedId })
    return { workId: item.workId, id: item.legacyId, title: article.title, slug: href.slice(1), href, aliases, feedId: item.feedId,
      status: 'Published', type: item.type, summary: String(item.summary || ''), category: String(item.category || ''),
      publishDate, publishDay: publishDate.slice(0, 10), lastEditedDate, lastEditedDay: lastEditedDate.slice(0, 10),
      tags: item.tags.map(String), tagItems: item.tags.map(name => ({name: String(name), color: 'gray'})),
      pageCoverThumbnail: cover, ext: {}, ...rendered }
  })
  const media = [...usedImages].sort().map(name => ({ name, sha256: digest(assets.get(name)) }))
  const releaseId = digest(JSON.stringify({schemaVersion: 1, site, records, entries, media, rendererVersion: input.rendererVersion}))
  const subscription = feeds(records, site)
  return { releaseId, manifest: { schemaVersion: 1, scope, releaseId, site, entries, media }, files: new Map([
    ['lib/db/confirmed.json', JSON.stringify(records, null, 2)],
    ['public/rss/feed.xml', subscription.rss],
    ['public/rss/atom.xml', subscription.atom],
    ['public/rss/feed.json', JSON.stringify(subscription.json, null, 2)],
    ...media.map(asset => ['public' + asset.name, assets.get(asset.name)])
  ]) }
}

async function main() {
  const [inputFile, mediaRoot, dependencyDir, outputRoot] = process.argv.slice(2)
  if (!inputFile || !mediaRoot || !dependencyDir || !outputRoot) throw Error('用法：node 隔离发布包.cjs 已选快照.json 媒体资料根目录 HEO候选目录 输出根目录')
  const resolve = name => require.resolve(name, { paths: [path.resolve(dependencyDir)] })
  const { marked } = await import(pathToFileURL(resolve('marked')).href)
  const { parseFragment } = await import(pathToFileURL(resolve('parse5')).href)
  const artifact = buildPublication(JSON.parse(fs.readFileSync(inputFile, 'utf8')), mediaRoot, { marked, parseFragment })
  const root = path.resolve(outputRoot)
  fs.mkdirSync(root, { recursive: true, mode: 0o700 })
  const final = path.join(root, artifact.releaseId)
  if (fs.existsSync(final)) throw Error('该发布版本已存在')
  const temp = fs.mkdtempSync(path.join(root, '.staging-'))
  for (const [name, content] of [['manifest.json', JSON.stringify(artifact.manifest, null, 2)], ...artifact.files]) {
    const target = path.join(temp, name)
    fs.mkdirSync(path.dirname(target), { recursive: true })
    fs.writeFileSync(target, content, { flag: 'wx' })
  }
  fs.renameSync(temp, final)
  console.log(final)
}

module.exports = { buildPublication }
if (require.main === module) main().catch(error => { console.error(error.message); process.exitCode = 1 })
