/* 只将指定发布包装入新建的 HEO 隔离环境。 */
const fs = require('node:fs')
const path = require('node:path')
const { createHash } = require('node:crypto')

function readVerifiedFile(bundle, relative, expected) {
  const bytes = fs.readFileSync(path.join(bundle, relative))
  if (createHash('sha256').update(bytes).digest('hex') !== expected) {
    throw Error('发布文件与清单摘要不符：' + relative)
  }
  return bytes
}

function installPublication(bundle, runtime) {
  const manifest = JSON.parse(fs.readFileSync(path.join(bundle, 'manifest.json'), 'utf8'))
  if (manifest.scope !== 'isolated-publication' || !/^[a-f0-9]{64}$/.test(manifest.releaseId)) {
    throw Error('隔离发布包无效')
  }
  const stylePath = 'styles/workbench-article.css'
  const style = readVerifiedFile(bundle, stylePath, manifest.themeSha256)
  const apiPath = path.join(runtime, 'lib/db/SiteDataApi.js')
  const api = fs.readFileSync(apiPath, 'utf8')
  const entry = 'export async function fetchGlobalAllData()'
  const resolver = "p.slug===route || ['article/'+p.id,'article/'+p.id.replaceAll('-','')].includes(route)"
  if (!api.includes(entry) || !api.includes(resolver)) throw Error('HEO 候选接口与发布适配不匹配')

  const site = manifest.site
  const settings = { TITLE: site.title, DESCRIPTION: site.description, AUTHOR: site.author, LINK: site.origin, HEO_POST_LIST_COVER: String(site.showPostCover ?? true) }
  const info = { title: site.title, description: site.description, link: site.origin }
  const wrapper = `
export async function fetchGlobalAllData(...args) {
  const props = await fetchCandidateSiteData(...args)
  return {
    ...props,
    siteInfo: { ...props.siteInfo, ...${JSON.stringify(info)} },
    NOTION_CONFIG: { ...props.NOTION_CONFIG, ...${JSON.stringify(settings)} }
  }
}
`
  const adapted = api.replace(entry, 'async function fetchCandidateSiteData()')
    .replace(resolver, "p.slug===route || p.aliases?.includes('/'+route)")
    .replace("if(route==='about')", "if(!post && route==='about')")
  fs.mkdirSync(path.join(runtime, 'styles'), { recursive: true })
  fs.writeFileSync(path.join(runtime, stylePath), style)
  fs.writeFileSync(apiPath, adapted + wrapper)
  for (const relative of ['lib/db/confirmed.json','public/rss/feed.xml','public/rss/atom.xml','public/rss/feed.json']) {
    fs.mkdirSync(path.dirname(path.join(runtime, relative)), { recursive: true })
    fs.copyFileSync(path.join(bundle, relative), path.join(runtime, relative))
  }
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
