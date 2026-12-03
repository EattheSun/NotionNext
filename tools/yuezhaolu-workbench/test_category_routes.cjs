const assert = require('node:assert/strict')
const fs = require('node:fs')
const path = require('node:path')
const os = require('node:os')
const { installPagination } = require('./HEO本地预览/列表分页适配.cjs')

const source = process.argv[2]
const runtime = fs.mkdtempSync(path.join(os.tmpdir(), 'heo-category-'))
const routes = ['pages/category/[category]/index.js', 'pages/category/[category]/page/[page].js']
const files = [...routes, 'pages/page/[page].js', 'pages/tag/[tag]/page/[page].js',
  'pages/search/[keyword]/page/[page].js', 'lib/db/SiteDataApi.js', 'themes/heo/components/BlogPostListPage.js']
for (const file of files) {
  fs.mkdirSync(path.dirname(path.join(runtime, file)), { recursive: true })
  fs.copyFileSync(path.join(source, file), path.join(runtime, file))
}
installPagination(runtime)
const contents = files.map(file => fs.readFileSync(path.join(runtime, file), 'utf8'))
installPagination(runtime)
files.forEach((file, index) => assert.equal(fs.readFileSync(path.join(runtime, file), 'utf8'), contents[index]))
for (const [index, file] of routes.entries()) {
  const filters = contents[index].match(/post => post && post\.category && post\.category === category(?:\.name)?/g)
  assert.equal(filters.length, index + 1, file)
  for (const expression of filters) {
    const category = expression.endsWith('.name') ? {name: '技术'} : '技术'
    const matches = Function('category', 'return (' + expression + ')')(category)
    assert.deepEqual(['技术', '技术随笔', '前沿技术'].map(value => matches({category:value})), [true,false,false])
  }
}
console.log('分类首页、分页正文、分页路径精确匹配；重复安装产物一致')
