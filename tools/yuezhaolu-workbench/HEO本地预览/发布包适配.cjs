/* 只将指定发布包装入新建的 HEO 隔离环境。 */
const fs = require('node:fs')
const path = require('node:path')
const { createHash } = require('node:crypto')
const { navigationComponentChanges } = require('./导航组件适配.cjs')
const { installHeroSettings } = require('./推荐设置适配.cjs')
const { installPagination } = require('./列表分页适配.cjs')
const { installRegistrationFooter } = require('./备案页脚适配.cjs')
const { installContextMenu } = require('./右键菜单适配.cjs')
const { installContactEmail } = require('./联系邮箱适配.cjs')
const { renderMachineIndex } = require('./机器读取入口.cjs')

function readVerifiedFile(bundle, relative, expected) {
  const bytes = fs.readFileSync(path.join(bundle, relative))
  if (createHash('sha256').update(bytes).digest('hex') !== expected) {
    throw Error('发布文件与清单摘要不符：' + relative)
  }
  return bytes
}

function installPublication(bundle, runtime, { runtimeReader = false } = {}) {
  const middlewarePath = path.join(runtime, 'middleware.ts')
  if (fs.existsSync(middlewarePath)) {
    const middleware = fs.readFileSync(middlewarePath, 'utf8')
    const clerkTypes = path.join(runtime, 'node_modules/@clerk/nextjs/dist/types/server/clerkMiddleware.d.ts')
    if (middleware.includes('await auth.protect(') && fs.existsSync(clerkTypes) &&
        fs.readFileSync(clerkTypes, 'utf8').includes('type ClerkMiddlewareAuth = () => ClerkMiddlewareAuthObject')) {
      fs.writeFileSync(middlewarePath, middleware.replace('await auth.protect(', 'await auth().protect('))
    }
  }
  const manifest = JSON.parse(fs.readFileSync(path.join(bundle, 'manifest.json'), 'utf8'))
  if (manifest.scope !== 'isolated-publication' || !/^[a-f0-9]{64}$/.test(manifest.releaseId)) {
    throw Error('隔离发布包无效')
  }
  const stylePath = 'styles/workbench-article.css'
  const style = readVerifiedFile(bundle, stylePath, manifest.themeSha256)
  const machinePath = 'public/llms.txt'
  // 旧包用自身路由清单恢复机器入口，不读取候选自带的固定文章链接。
  const machineIndex = runtimeReader ? null : manifest.machineIndexSha256 === undefined
    ? renderMachineIndex(manifest.site, JSON.parse(fs.readFileSync(path.join(bundle, 'lib/db/confirmed.json'), 'utf8')), manifest.entries)
    : readVerifiedFile(bundle, machinePath, manifest.machineIndexSha256)
  const apiPath = path.join(runtime, 'lib/db/SiteDataApi.js')
  const api = fs.readFileSync(apiPath, 'utf8')
  const entry = 'export async function fetchGlobalAllData()'
  const resolver = "p.slug===route || ['article/'+p.id,'article/'+p.id.replaceAll('-','')].includes(route)"
  if (!api.includes(entry) || !api.includes(resolver)) throw Error('HEO 候选接口与发布适配不匹配')

  const site = manifest.site
  if (!runtimeReader && site.aboutPage) {
    const { id, sha256, html } = site.aboutPage
    if (!/^[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}$/.test(id) ||
        createHash('sha256').update(html).digest('hex') !== sha256) throw Error('独立页清单无效')
    const pageDirectory = path.join(runtime, 'pages/article')
    fs.mkdirSync(pageDirectory, { recursive: true })
    const main = html.match(/<main [^>]*>([\s\S]*?)<\/main>/)
    if (!main) throw Error('关于页正文缺失')
    const moduleText = `import Head from 'next/head'
    export default function AboutPage() {
      return <><Head><title>关于 · 月昭录</title></Head>
        <main data-page-id={${JSON.stringify(id)}} className="original-about"
          dangerouslySetInnerHTML={{ __html: ${JSON.stringify(main[1])} }} />
        <style jsx global>{\` .original-about{max-width:45rem;margin:3rem auto;padding:0 1rem;line-height:1.7}.original-about img{max-width:100%;height:auto}\`}</style>
      </>
    }
    `
    for (const key of [id, id.replaceAll('-', '')]) {
      fs.writeFileSync(path.join(pageDirectory, key + '.js'), moduleText, { flag: 'wx' })
    }
  }
  const settings = { TITLE: site.title, DESCRIPTION: site.description, AUTHOR: site.author, BIO: site.bio, LINK: site.origin, HEO_POST_LIST_COVER: String(site.showPostCover ?? true),
    HEO_HERO_RECOMMEND_POST_TAG: site.heroRecommendTag ?? '推荐',
    HEO_HERO_RECOMMEND_POST_SORT_BY_UPDATE_TIME: String(site.heroRecommendSortByUpdated ?? false),
    POSTS_PER_PAGE: site.postsPerPage ?? 12, POSTS_SORT_BY: site.postsSortBy ?? 'manual', BEI_AN: site.beiAn ?? undefined,
    BEI_AN_LINK: site.beiAnLink ?? undefined, BEI_AN_GONGAN: site.beiAnGongAn ?? undefined,
    CUSTOM_RIGHT_CLICK_CONTEXT_MENU: site.customRightClickMenu === true,
    CONTACT_EMAIL: typeof site.contactEmail === 'string' ? Buffer.from(site.contactEmail, 'utf8').toString('base64') : undefined }
  if (runtimeReader || site.notice !== undefined) {
    const noticePath = path.join(runtime, 'themes/heo/components/Announcement.js')
    const component = fs.readFileSync(noticePath, 'utf8')
    const blockMap = '  if (post?.blockMap) {'
    if (!component.includes(blockMap)) throw Error('HEO 候选公告组件不兼容')
    fs.writeFileSync(noticePath, component.replace(blockMap, `  if (typeof post?.plainText === 'string') {
    return <div id='announcement-content' style={{ whiteSpace: 'pre-wrap', overflowWrap: 'anywhere' }}>{post.plainText}</div>
  }
${blockMap}`))
  }
  const info = { title: site.title, description: site.description, link: site.origin }
  const navigation = site.navigation
  if (navigation !== undefined && !Array.isArray(navigation)) throw Error('发布包菜单格式无效')
  const menuFiles = runtimeReader || navigation !== undefined ? navigationComponentChanges(runtime) : []
  if (navigation !== undefined) settings.CUSTOM_MENU = true
  const wrapper = `
import { countWords } from '../plugins/wordCount'
import { orderWebsiteLists } from './workbench-post-order'

export async function fetchGlobalAllData(...args) {
  const props = await fetchCandidateSiteData(...args)
  return {
    ...orderWebsiteLists(props, ${JSON.stringify(settings.POSTS_SORT_BY)}),
    siteInfo: { ...props.siteInfo, ...${JSON.stringify(info)} },
    ${site.notice === undefined ? '' : 'notice: ' + JSON.stringify(site.notice ? { plainText: site.notice } : null) + ','}
    ${navigation === undefined ? '' : 'customMenu: ' + JSON.stringify(navigation) + ','}
    NOTION_CONFIG: { ...props.NOTION_CONFIG, ...${JSON.stringify(settings)} }
  }
}
`
  let pageApi = api
  if (site.subscriptionHtml !== undefined) {
    const placeholder = `'<article><h1>订阅月昭录</h1><a href="/rss/feed.xml">RSS 订阅</a></article>'`
    if (!api.includes(placeholder)) throw Error('订阅页模板与候选不匹配')
    pageApi = api.replace(placeholder, () => JSON.stringify('<article><h1>订阅月昭录</h1>' + site.subscriptionHtml + '</article>'))
  }
  const detail = 'return {...props,post:post||null}'
  if (!pageApi.includes(detail)) throw Error('HEO 文章详情数据接口与发布适配不匹配')
  const adapted = pageApi.replace(detail, `if (post?.type === 'Post' && typeof post.searchText === 'string' &&
    (!Number.isInteger(post.wordCount) || !Number.isInteger(post.readTime))) {
    post = {...post, ...countWords(post.searchText)}
  }
  ${detail}`).replace(entry, 'async function fetchCandidateSiteData()')
    .replace(resolver, "p.slug===route || p.aliases?.includes('/'+route)")
    .replace("if(route==='about')", "if(!post && route==='about')")
  fs.mkdirSync(path.join(runtime, 'styles'), { recursive: true })
  fs.writeFileSync(path.join(runtime, stylePath), style)
  fs.writeFileSync(apiPath, runtimeReader ? api : adapted + wrapper)
  fs.copyFileSync(path.join(__dirname, "文章排序.js"), path.join(runtime, "lib/db/workbench-post-order.js"))
  const headerPath = path.join(runtime, 'themes/heo/components/PostHeader.js')
  const header = fs.readFileSync(headerPath, 'utf8')
  const legacyCover = 'post?.pageCover ? post.pageCover : siteInfo?.pageCover'
  if (!header.includes(legacyCover)) throw Error('HEO 文章头图组件与发布适配不匹配')
  const archivePath = path.join(runtime, 'pages/archive/index.js')
  const archive = fs.readFileSync(archivePath, 'utf8')
  const headerMonth = "formatDateFmt(post?.publishDate, 'yyyy-MM')"
  const archiveMonth = "formatDateFmt(post.publishDate, 'yyyy-MM')"
  if (!header.includes(headerMonth) || !archive.includes(archiveMonth)) {
    throw Error('HEO 发布日期归档入口与发布适配不匹配')
  }
  fs.writeFileSync(headerPath, header
    .replace(legacyCover, 'post?.pageCover || post?.pageCoverThumbnail || siteInfo?.pageCover')
    .replace(headerMonth, 'post.publishDay.slice(0, 7)')
    .replace("import { formatDateFmt } from '@/lib/utils/formatDate'\n", ''))
  fs.writeFileSync(archivePath, archive.replace(archiveMonth, "post.publishDay?.slice(0, 7) || " + archiveMonth))
  installHeroSettings(runtime)
  installPagination(runtime)
  installRegistrationFooter(runtime)
  installContactEmail(runtime)
  installContextMenu(runtime)
  for (const [filename, content] of menuFiles) fs.writeFileSync(filename, content)
  if (runtimeReader) {
    // 账号页仍依赖旧的静态接口，只给它空清单，避免把构建时文章写进客户端数据。
    fs.writeFileSync(path.join(runtime, 'lib/db/confirmed.json'), '[]')
    return
  }
  for (const relative of ['lib/db/confirmed.json','public/rss/feed.xml','public/rss/atom.xml','public/rss/feed.json']) {
    fs.mkdirSync(path.dirname(path.join(runtime, relative)), { recursive: true })
    fs.copyFileSync(path.join(bundle, relative), path.join(runtime, relative))
  }
  fs.writeFileSync(path.join(runtime, machinePath), machineIndex)
  if (fs.existsSync(path.join(runtime, 'public/media'))) throw Error('运行目录含旧版正文媒体')
  for (const asset of manifest.media) {
    if (!/^\/media\/[a-f0-9]{64}\.(png|jpe?g|webp|gif)$/.test(asset.name)) throw Error('公开媒体路径无效')
    const relative = 'public' + asset.name
    fs.mkdirSync(path.dirname(path.join(runtime, relative)), { recursive: true })
    fs.writeFileSync(path.join(runtime, relative), readVerifiedFile(bundle, relative, asset.sha256))
  }
}

if (require.main === module) installPublication(process.argv[2], process.argv[3])
module.exports = { installPublication }
