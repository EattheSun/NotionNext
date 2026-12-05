const fs = require('node:fs')
const path = require('node:path')

function installHeroSettings(runtime) {
  const configFile = path.join(runtime, 'lib/config.js')
  const config = fs.readFileSync(configFile, 'utf8')
  const hook = '    val = global.NOTION_CONFIG?.[key] || global.THEME_CONFIG?.[key]'
  if (!config.includes(hook)) throw Error('HEO 推荐配置读取位置不匹配')
  // 标签可能是空串、数字或 false 字样。按原文本筛选，跳过通用值转换。
  fs.writeFileSync(configFile, config.replace(hook, [
    '    if (key === "HEO_HERO_RECOMMEND_POST_TAG" && typeof global.NOTION_CONFIG?.[key] === "string") {',
    '      return global.NOTION_CONFIG[key]',
    '    }',
    hook
  ].join('\n')))

  const apiFile = path.join(runtime, 'lib/db/SiteDataApi.js')
  const api = fs.readFileSync(apiFile, 'utf8')
  const recent = 'latestPosts:[...pages].sort((a,b)=>b.publishDate.localeCompare(a.publishDate))'
  if (!api.includes(recent)) throw Error('HEO 最近更新读取位置不匹配')
  // 对齐原站最近更新：仅公开文章，日期缺省时回退发布日期。
  fs.writeFileSync(apiFile, api.replace(recent, [
    'latestPosts:pages.filter(page => page.type === "Post" && page.status === "Published")',
    '  .sort((a, b) => Date.parse(b.lastEditedDate || b.publishDate) - Date.parse(a.lastEditedDate || a.publishDate))',
    '  .slice(0, 6)'
  ].join('\n')))
  const sidebarFile = path.join(runtime, 'themes/heo/components/LatestPostsGroupMini.js')
  const sidebar = fs.readFileSync(sidebarFile, 'utf8')
  const signature = 'LatestPostsGroupMini({ latestPosts, siteInfo }) {'
  if (!sidebar.includes(signature) || !sidebar.includes('{post.lastEditedDay}')) throw Error('最新发布侧栏结构不匹配')
  fs.writeFileSync(sidebarFile, sidebar.replace(signature, [
    'LatestPostsGroupMini({ allNavPages, siteInfo }) {',
    '  const latestPosts = (allNavPages || []).filter(post => post.status === "Published" && post.type === "Post")',
    '    .sort((a, b) => b.publishDay.localeCompare(a.publishDay)).slice(0, 6)'
  ].join('\n')).replace('{post.lastEditedDay}', '{post.publishDay}'))

}

if (require.main === module) installHeroSettings(process.argv[2])
module.exports = { installHeroSettings }
