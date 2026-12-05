const fs = require('node:fs')
const path = require('node:path')
const { installPublication } = require('./发布包适配.cjs')
const { installRuntimeResources } = require('./公开选集资源适配.cjs')

const pages = [
  'index.js', 'page/[page].js', 'archive/index.js',
  'category/index.js', 'category/[category]/index.js', 'category/[category]/page/[page].js',
  'tag/index.js', 'tag/[tag]/index.js', 'tag/[tag]/page/[page].js',
  'search/index.js', 'search/[keyword]/index.js', 'search/[keyword]/page/[page].js'
]

const details = {
  '[prefix]/index.js': 'prefix',
  '[prefix]/[slug]/index.js': 'prefix, slug',
  '[prefix]/[slug]/[...suffix].js': 'prefix, slug, suffix'
}

function adaptList(route, input) {
  let res
  const code = input.replace(
    /export async function get(?:Static|ServerSide)Props\((.*)\) \{\n/,
    (_, args) => {
      res = args === 'req' ? 'req.res' : 'res'
      const signature = args === 'req' ? args : args.slice(0, -2) + ', res }'
      return `export async function getServerSideProps(${signature}) {\n  ${res}.setHeader('Cache-Control', 'no-store')\n`
    }
  )
  if (!res) throw new Error('HEO 列表数据入口不匹配：' + route)
  let result = code.replace("@/lib/db/SiteDataApi'", "@/lib/db/SiteDataApi.server'")
    .replace(/\nexport (?:async )?function getStaticPaths\([^\n]*\) \{[\s\S]*?\n\}\n/, '\n')
    .replace(/,\n    revalidate: process\.env\.EXPORT[\s\S]*?props\.NOTION_CONFIG\n        \)/, '')
    .replace(/(  (?:const|let) props = await fetchGlobalAllData\([\s\S]*?\)\n)/,
      `$1  ${res}.setHeader('X-Yuezhaolu-Release', props.releaseId)\n`)

  if (route.startsWith('search/[keyword]')) {
    result = result.replace('import { fetchGlobalAllData }', 'import { fetchGlobalAllData, findPublishedPosts, loadSnapshot }')
      .replace('  const props = await fetchGlobalAllData({', '  const snapshot = loadSnapshot()\n  const props = await fetchGlobalAllData({\n    snapshot,')
      .replace('await filterByMemCache(allPosts, keyword)', 'findPublishedPosts(allPosts, keyword, snapshot)')
      .replace('  props.keyword = keyword', '  delete props.allPages\n  props.keyword = keyword')
    const end = result.indexOf('/**', result.indexOf('  props.keyword = keyword'))
    if (end < 0) throw new Error('HEO 搜索索引入口不匹配：' + route)
    result = result.slice(0, end).trimEnd() + '\n\nexport default Index\n'
  } else if (route === 'tag/[tag]/index.js') {
    result = result.replace(/\n\/\*\*\n \* 获取所有的标签[\s\S]*?\n\}\n/, '\n')
  }

  if (/getStaticProps|getStaticPaths|revalidate:|confirmed\.json/.test(result) ||
      !result.includes('X-Yuezhaolu-Release')) throw new Error('HEO 列表仍绑定构建快照：' + route)
  return result
}

function adaptDetail(route, input) {
  const staticPaths = input.indexOf('export async function getStaticPaths')
  if (staticPaths < 0) throw new Error('HEO 详情路由不匹配：' + route)
  let code = input.slice(0, staticPaths)
    .replace(/^import .* from '.*(?:SiteDataApi|@\/lib\/utils\/buildMode|@\/lib\/build\/prefetch|@\/lib\/utils\/post)'\n/gm, '')
  if (route === '[prefix]/[slug]/index.js') {
    code = "import Head from 'next/head'\n" + code
    code = code.replace('  return <Slug {...props} />', `  const about = props.originalAbout
  if (about) {
    return <><Head><title>关于 · 月昭录</title></Head>
      <main data-page-id={about.id} className="original-about"
        dangerouslySetInnerHTML={{ __html: about.html }} />
      <style jsx global>{\` .original-about{max-width:45rem;margin:3rem auto;padding:0 1rem;line-height:1.7}.original-about img{max-width:100%;height:auto}\`}</style>
    </>
  }
  return <Slug {...props} />`)
  }
  const params = details[route]
  return code + `export async function getServerSideProps({ params: { ${params} }, res }) {
  const { resolvePostProps } = await import('@/lib/db/SiteDataApi.server')
  res.setHeader('Cache-Control', 'no-store')
  const props = await resolvePostProps({ ${params} })
  res.setHeader('X-Yuezhaolu-Release', props.releaseId)
  return props.post || props.originalAbout ? { props } : { notFound: true }
}

export default ${route === '[prefix]/index.js' ? 'Slug' : 'PrefixSlug'}
`
}

function installRuntimePages(bundle, runtime) {
  installPublication(bundle, runtime, { runtimeReader: true })
  installRuntimeResources(runtime)
  const editPage = (name, edit) => {
    const file = path.join(runtime, 'pages', name)
    fs.writeFileSync(file, edit(fs.readFileSync(file, 'utf8')))
  }
  for (const route of pages) editPage(route, text => adaptList(route, text))
  for (const route of Object.keys(details)) editPage(route, text => adaptDetail(route, text))
  editPage('404.js', text => text
    .replace("import { fetchGlobalAllData } from '@/lib/db/SiteDataApi'\n", '')
    .replace(/\nexport async function getStaticProps\(req\) \{[\s\S]*?\n\}\n/, '\n'))
  const sitemap = fs.readFileSync(path.join(__dirname, '发布站点地图.js'), 'utf8')
    .replace("SiteDataApi'", "SiteDataApi.server'")
    .replace('const { siteInfo, allPages }', 'const { siteInfo, allPages, releaseId }')
    .replace('  const paths =', "  context.res.setHeader('Cache-Control', 'no-store')\n  context.res.setHeader('X-Yuezhaolu-Release', releaseId)\n  const paths =")
  fs.writeFileSync(path.join(runtime, 'pages/sitemap.xml.js'), sitemap)
  fs.copyFileSync(path.join(__dirname, '公开选集页面数据.server.js'), path.join(runtime, 'lib/db/SiteDataApi.server.js'))
  fs.appendFileSync(path.join(runtime, 'pages/_app.js'), "\nimport '../styles/workbench-article.css'\n")
}

if (require.main === module) installRuntimePages(process.argv[2], process.argv[3])
module.exports = { installRuntimePages }
