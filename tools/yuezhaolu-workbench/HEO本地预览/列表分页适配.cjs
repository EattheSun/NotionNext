const fs = require('node:fs')
const path = require('node:path')

function installPagination(runtime) {
  const changes = new Map()
  const stage = (file, source, target) => {
    const filename = path.join(runtime, file)
    const content = changes.get(filename) ?? fs.readFileSync(filename, 'utf8')
    if (content.includes(target) && (!content.includes(source) || target.includes(source))) return
    if (!content.includes(source)) throw Error('HEO 分页读取位置不匹配：' + file)
    changes.set(filename, content.replace(source, target))
  }

  // 候选清单包含独立页；分页总数只计算首页实际使用的公开博文。
  stage('lib/db/SiteDataApi.js', 'postCount:pages.length',
    'postCount:pages.filter(page => page.type === "Post" && page.status === "Published").length')
  stage('themes/heo/components/BlogPostListPage.js', 'const showPagination = postCount >= POSTS_PER_PAGE',
    'const showPagination = postCount > POSTS_PER_PAGE')

  const pageSize = "  const POSTS_PER_PAGE = siteConfig('POSTS_PER_PAGE', 12, props?.NOTION_CONFIG)"
  for (const route of ['page/[page].js', 'category/[category]/page/[page].js', 'tag/[tag]/page/[page].js', 'search/[keyword]/page/[page].js']) {
    stage('pages/' + route, pageSize, [
      pageSize,
      '  const pageNumber = Number(page)',
      '  if (!/^[1-9]\\d*$/.test(page) || !Number.isSafeInteger(pageNumber) || pageNumber > Math.ceil(props.postCount / POSTS_PER_PAGE)) {',
      '    return { notFound: true }',
      '  }'
    ].join('\n'))
    // 首次访问动态页时等待页码验证，免得返回空白的 200 响应。
    if (!route.startsWith('search/')) stage('pages/' + route, 'fallback: true', "fallback: 'blocking'")
  }
  for (const route of ['index.js', 'page/[page].js']) {
    const file = 'pages/category/[category]/' + route
    stage(file, 'post.category.includes(category)', 'post.category === category')
    if (route.startsWith('page/')) {
      stage(file, 'post.category.includes(category.name)', 'post.category === category.name')
    }
  }
  for (const [filename, content] of changes) fs.writeFileSync(filename, content)
}

if (require.main === module) installPagination(process.argv[2])
module.exports = { installPagination }
