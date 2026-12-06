/* 本机隔离发布生成器。输入须显式选择不可变快照。 */
const crypto = require('node:crypto')
const fs = require('node:fs')
const path = require('node:path')
const { execFileSync } = require('node:child_process')
const { renderArticle } = require('./HEO本地预览/article-layout.js')
const { renderMachineIndex, canonicalPath } = require('./HEO本地预览/机器读取入口.cjs')
const { pathToFileURL } = require('node:url')

const scope = 'isolated-publication'
const uuid = /^[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}$/
const sha = /^[a-f0-9]{64}$/
const kinds = { '.png': 'image/png', '.jpg': 'image/jpeg', '.jpeg': 'image/jpeg', '.webp': 'image/webp', '.gif': 'image/gif' }
const topLevel = new Set(['api', '_next', 'workbench', 'preview', 'preview-media', 'media', 'rss', 'search', 'archive', 'category', 'tag', 'subscribe', 'sitemap.xml', 'robots.txt'])
const escape = value => String(value).replace(/[&<>"']/g, char => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'})[char])
const digest = bytes => crypto.createHash('sha256').update(bytes).digest('hex')

function validRoute(route) {
  if (typeof route !== 'string' || !canonicalPath.test(route) || topLevel.has(route.split('/')[1].toLowerCase())) {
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

function feeds(records, site) {
  const posts = records.filter(record => record.type === 'Post')
  const absolute = suffix => new URL(suffix, site.origin).href
  const feedDate = posts.map(post => post.lastEditedDate).sort().at(-1) || '1970-01-01T00:00:00.000Z'
  const feedBody = post => post.localHtml.replace(/src="\/media\//g, 'src="' + new URL('/media/', site.origin).href)
  const xml = '<?xml version="1.0" encoding="UTF-8"?>'
  const rss = xml + '<rss version="2.0"><channel><title>' + escape(site.title) + '</title><link>' + absolute('/') + '</link><description>' + escape(site.description) + '</description>' +
    posts.map(post => '<item><title>' + escape(post.title) + '</title><link>' + absolute(post.href) + '</link><guid isPermaLink="false">' + escape(post.feedId) + '</guid><pubDate>' + new Date(post.publishDate).toUTCString() + '</pubDate><description>' + escape(feedBody(post)) + '</description></item>').join('') + '</channel></rss>'
  const atom = xml + '<feed xmlns="http://www.w3.org/2005/Atom"><id>' + absolute('/') + '</id><title>' + escape(site.title) + '</title><updated>' + feedDate + '</updated><author><name>' + escape(site.author) + '</name>' + (site.contactEmail ? '<email>' + escape(site.contactEmail) + '</email>' : '') + '</author>' +
    posts.map(post => '<entry><id>' + escape(post.feedId) + '</id><title>' + escape(post.title) + '</title><updated>' + post.lastEditedDate + '</updated><link href="' + absolute(post.href) + '"/><content type="html">' + escape(feedBody(post)) + '</content></entry>').join('') + '</feed>'
  const json = { version: 'https://jsonfeed.org/version/1.1', title: site.title, home_page_url: absolute('/'), feed_url: absolute('/rss/feed.json'),
    items: posts.map(post => ({ id: post.feedId, url: absolute(post.href), title: post.title, date_published: post.publishDate, date_modified: post.lastEditedDate, content_html: feedBody(post) })) }
  return { rss, atom, json }
}

function buildPublication(input, mediaRoot, { marked, parseFragment, layout, articleCss }) {
  if (input.schemaVersion !== 1 || input.scope !== scope || !Array.isArray(input.items) || typeof input.rendererVersion !== 'string' || !input.rendererVersion) throw Error('隔离发布清单版本或范围不匹配')
  if (!Array.isArray(layout?.bodies) || layout.bodies.length !== input.items.length || typeof layout.statementHtml !== 'string' || !Buffer.isBuffer(articleCss)) {
    throw Error('须提供共享正文布局和主题样式')
  }
  const origin = new URL(input.site.origin)
  if (origin.protocol !== 'https:' || origin.username || origin.password || input.site.origin !== origin.origin) throw Error('官网域名必须为规范 HTTPS 来源')
  const showPostCover = input.site.showPostCover ?? true
  if (typeof showPostCover !== 'boolean') throw Error('文章列表封面设置无效')
  const heroRecommendTag = input.site.heroRecommendTag ?? '推荐'
  const heroRecommendSortByUpdated = input.site.heroRecommendSortByUpdated ?? false
  if (typeof heroRecommendTag !== 'string' || heroRecommendTag.length > 80 || typeof heroRecommendSortByUpdated !== 'boolean') {
    throw Error('首页推荐设置无效')
  }
  const postsPerPage = input.site.postsPerPage ?? 12
  if (!Number.isSafeInteger(postsPerPage) || postsPerPage < 1) throw Error('文章每页篇数无效')
  const postsSortBy = input.site.postsSortBy ?? 'manual'
  if (!['manual', 'date'].includes(postsSortBy)) throw Error('文章列表顺序无效')
  const { beiAn, beiAnLink, beiAnGongAn } = input.site
  for (const [value, limit] of [[beiAn, 120], [beiAnLink, 2048], [beiAnGongAn, 120]]) {
    if (value != null && (typeof value !== 'string' || value.length > limit)) throw Error('备案设置无效')
  }
  if (beiAnLink) {
    const url = new URL(beiAnLink)
    if (!/^https?:\/\/[^/]/i.test(beiAnLink) || !['http:', 'https:'].includes(url.protocol) ||
        url.username || url.password || url.port === '0' || /[\s\x00-\x1f\x7f\\]/.test(beiAnLink)) {
      throw Error('备案查询链接无效')
    }
  }
  if (beiAnGongAn && !/[0-9]+号?$/.test(beiAnGongAn)) throw Error('公安备案号格式无效')
  const customRightClickMenu = input.site.customRightClickMenu ?? false
  if (typeof customRightClickMenu !== 'boolean') throw Error('官网右键菜单设置无效')
  const contactEmail = input.site.contactEmail ?? undefined
  if (contactEmail !== undefined && (typeof contactEmail !== 'string' || contactEmail.length > 254 ||
    (contactEmail && !/^[a-zA-Z0-9.!#$%&'*+\/=?^_\x60{|}~-]{1,64}@[a-zA-Z0-9](?:[a-zA-Z0-9-]{0,61}[a-zA-Z0-9])?(?:\.[a-zA-Z0-9](?:[a-zA-Z0-9-]{0,61}[a-zA-Z0-9])?)*$/.test(contactEmail)))) {
    throw Error('公开联系邮箱无效')
  }
  const bio = input.site.bio
  if (bio !== undefined && (typeof bio !== 'string' || !bio.trim() ||
      [...bio].length > 120 || /[\x00-\x1f\x7f]/.test(bio))) throw Error('官网身份介绍文案无效')
  const notice = input.site.notice ?? undefined
  if (notice !== undefined && (typeof notice !== 'string' || [...notice].length > 1000)) throw Error('官网公告无效')
  const subscriptionText = fs.readFileSync(path.join(__dirname, 'HEO本地预览/订阅说明.txt'), 'utf8').trim()
  const subscriptionHtml = subscriptionText.split(/\n\s*\n/).map(block => {
    if (block === origin.origin + '/rss/feed.xml') return '<p><a href="/rss/feed.xml">' + escape(block) + '</a></p>'
    const lines = block.split('\n')
    if (lines.every(line => line.startsWith('- '))) return '<ul>' + lines.map(line => '<li>' + escape(line.slice(2)) + '</li>').join('') + '</ul>'
    return '<p>' + escape(block) + '</p>'
  }).join('')
  const site = { subscriptionHtml, notice, origin: origin.origin, title: String(input.site.title), description: String(input.site.description), author: String(input.site.author), showPostCover, heroRecommendTag, heroRecommendSortByUpdated, postsPerPage, postsSortBy, beiAn, beiAnLink, beiAnGongAn, contactEmail, customRightClickMenu }
  if (bio !== undefined) site.bio = bio
  if (Object.hasOwn(input.site, 'navigationItems')) {
    if (!Array.isArray(layout.navigation)) throw Error('网站菜单无效')
    site.navigation = layout.navigation
  }
  const routes = new Set()
  const feedIds = new Set()
  const works = new Set()
  const assets = new Map()
  const usedImages = new Set()
  const entries = []
  const records = input.items.map((item, index) => {
    const snapshot = item.snapshot
    const article = snapshot.articles?.[0]
    if (snapshot.scope !== 'local-preview' || snapshot.schemaVersion !== 1 || snapshot.articles?.length !== 1 ||
        !uuid.test(item.workId) || article?.id !== item.workId || !sha.test(item.previewVersion) || snapshot.version !== item.previewVersion ||
        works.has(item.workId) || !uuid.test(item.legacyId)) throw Error('选择的作品或快照无效')
    works.add(item.workId)
    if (!Array.isArray(item.aliases) || !Array.isArray(item.tags) || !Array.isArray(article.attachments)) throw Error('附件、别名或标签无效')
    const href = validRoute(item.canonicalPath)
    const aliases = [...new Set([...item.aliases, '/article/' + item.legacyId, '/article/' + item.legacyId.replaceAll('-', '')])].map(validRoute).filter(alias => alias !== href).sort()
    for (const route of [href, ...aliases]) {
      if (routes.has(route.toLowerCase())) throw Error('文章路径冲突')
      routes.add(route.toLowerCase())
    }
    if (typeof item.feedId !== 'string' || !item.feedId || feedIds.has(item.feedId)) throw Error('订阅身份缺失或重复')
    feedIds.add(item.feedId)
    const media = new Map()
    const independentCover = item.cover && typeof item.cover === 'object' ? item.cover : null
    const attachments = independentCover ? [...article.attachments, independentCover] : article.attachments
    for (const attachment of attachments) {
      const source = safeFile(mediaRoot, attachment.source)
      const ext = path.extname(source).toLowerCase()
      const bytes = fs.readFileSync(source)
      if (!kinds[ext] || bytes.length > 20 * 1024 * 1024 || !matchesImage(bytes, ext) || digest(bytes) !== attachment.sha256) throw Error('媒体类型或摘要有误')
      if (attachment === independentCover && kinds[ext] !== attachment.mime) throw Error('封面媒体类型不符')
      const target = '/media/' + attachment.sha256 + ext
      media.set(attachment.source, target)
      assets.set(target, bytes)
    }
    const { localHtml, searchText, usedMedia, wordCount, readTime } = renderArticle({
      body: layout.bodies[index], media, statementHtml: layout.statementHtml, marked, parseFragment, requireImages: true
    })
    const cover = item.cover ? media.get(independentCover?.source || item.cover) : ''
    if (item.cover && !cover) throw Error('封面不在所选附件中')
    if (cover) usedImages.add(cover)
    for (const image of usedMedia) usedImages.add(image)
    const publishDate = new Date(item.publishDate).toISOString()
    const lastEditedDate = new Date(item.lastEditedDate).toISOString()
    if (!['Post', 'Page'].includes(item.type)) throw Error('文章类型无效')
    entries.push({ workId: item.workId, previewVersion: item.previewVersion, canonicalPath: href, aliases, feedId: item.feedId,
      ...(independentCover ? {cover: {path: cover, mime: independentCover.mime, sha256: independentCover.sha256, version: independentCover.version}} : {}) })
    return { workId: item.workId, id: item.legacyId, title: article.title, slug: href.slice(1), href, aliases, feedId: item.feedId,
      status: 'Published', type: item.type, summary: String(item.summary || ''), category: String(item.category || ''),
      publishDate, publishDay: publishDate.slice(0, 10), lastEditedDate, lastEditedDay: lastEditedDate.slice(0, 10),
      tags: item.tags.map(String), tagItems: item.tags.map(name => ({name: String(name), color: 'gray'})),
      pageCover: cover, pageCoverThumbnail: cover, ext: {}, localHtml, searchText, wordCount, readTime }
  })
  if (input.aboutPageId !== undefined) {
    const id = input.aboutPageId
    if (!uuid.test(id)) throw Error('关于页标识无效')
    const directory = path.join(mediaRoot, 'about')
    const aliases = [id, id.replaceAll('-', '')]
    if (aliases.some(key => routes.has('/article/' + key))) throw Error('独立页与文章地址冲突')
    const html = fs.readFileSync(path.join(directory, 'article', id, 'index.html'), 'utf8')
    site.aboutPage = { id, sha256: digest(html) }
    for (const match of html.matchAll(/<img src="(\/media\/([0-9a-f]{64})\.jpg)"/g)) {
      const bytes = fs.readFileSync(path.join(directory, match[1].slice(1)))
      if (digest(bytes) !== match[2] || !matchesImage(bytes, '.jpg')) throw Error('关于页图片校验失败')
      assets.set(match[1], bytes)
      usedImages.add(match[1])
    }
    site.aboutPage.html = html
  }
  const media = [...usedImages].sort().map(name => ({ name, sha256: digest(assets.get(name)) }))
  const themeSha256 = digest(articleCss)
  const machineIndex = renderMachineIndex(site, records, entries)
  const machineIndexSha256 = digest(machineIndex)
  const releaseId = digest(JSON.stringify({schemaVersion: 1, site, records, entries, media, themeSha256, machineIndexSha256, rendererVersion: input.rendererVersion}))
  const subscription = feeds(records, site)
  return { releaseId, manifest: { schemaVersion: 1, scope, releaseId, site, entries, media, themeSha256, machineIndexSha256 }, files: new Map([
    ['lib/db/confirmed.json', JSON.stringify(records, null, 2)],
    ['styles/workbench-article.css', articleCss],
    ['public/llms.txt', machineIndex],
    ['public/rss/feed.xml', subscription.rss],
    ['public/rss/atom.xml', subscription.atom],
    ['public/rss/feed.json', JSON.stringify(subscription.json, null, 2)],
    ...media.map(asset => ['public' + asset.name, assets.get(asset.name)])
  ]) }
}

function readLayout(bodies, navigationItems) {
  // 复用工作台预览的声明去重与渲染规则。文稿经标准输入传入，不进入命令行。
  const library = path.join(__dirname, '../../01-总资料/排版主题')
  const program = [
    'import json, sys',
    'sys.path.insert(0, sys.argv[1])',
    'sys.path.insert(0, sys.argv[2])',
    'from article_statement import strip_statement, statement_html',
    'from site_navigation import heo_menu, validate',
    'payload = json.load(sys.stdin)',
    'result = dict(bodies=[strip_statement(body) for body in payload["bodies"]], statementHtml=statement_html("moon", inline=False))',
    'if "navigationItems" in payload: result["navigation"] = heo_menu(validate(payload["navigationItems"]))',
    'json.dump(result, sys.stdout, ensure_ascii=False)'
  ].join('\n')
  const result = execFileSync('python3', ['-B', '-X', 'utf8', '-c', program, library, __dirname], {
    input: JSON.stringify({bodies, navigationItems}), encoding: 'utf8', maxBuffer: 32 * 1024 * 1024
  })
  return JSON.parse(result)
}

async function main() {
  const [inputFile, mediaRoot, dependencyDir, outputRoot] = process.argv.slice(2)
  if (!inputFile || !mediaRoot || !dependencyDir || !outputRoot) throw Error('用法：node 隔离发布包.cjs 已选快照.json 媒体资料根目录 HEO候选目录 输出根目录')
  const resolve = name => require.resolve(name, { paths: [path.resolve(dependencyDir)] })
  const { marked } = await import(pathToFileURL(resolve('marked')).href)
  const { parseFragment } = await import(pathToFileURL(resolve('parse5')).href)
  const input = JSON.parse(fs.readFileSync(inputFile, 'utf8'))
  if (!Array.isArray(input.items)) throw Error('缺少明确选中的作品列表')
  const layout = readLayout(input.items.map(item => item.snapshot.articles[0].body), input.site.navigationItems)
  const articleCss = fs.readFileSync(path.join(__dirname, 'HEO本地预览/黑金排版.css'))
  const artifact = buildPublication(input, mediaRoot, { marked, parseFragment, layout, articleCss })
  const root = path.resolve(outputRoot)
  fs.mkdirSync(root, { recursive: true, mode: 0o700 })
  const final = path.join(fs.realpathSync(root), artifact.releaseId)
  const files = [['manifest.json', JSON.stringify(artifact.manifest, null, 2)], ...artifact.files]
  if (fs.existsSync(final)) {
    for (const [name, content] of files) {
      const target = path.join(final, name)
      if (fs.realpathSync(target) !== target || !fs.readFileSync(target).equals(Buffer.from(content))) {
        throw Error('已有同版发布包内容不一致')
      }
    }
    console.log(final)
    return
  }
  const temp = fs.mkdtempSync(path.join(root, '.staging-'))
  for (const [name, content] of files) {
    const target = path.join(temp, name)
    fs.mkdirSync(path.dirname(target), { recursive: true })
    fs.writeFileSync(target, content, { flag: 'wx' })
  }
  fs.renameSync(temp, final)
  console.log(final)
}

module.exports = { buildPublication }
if (require.main === module) main().catch(error => { console.error(error.message); process.exitCode = 1 })
