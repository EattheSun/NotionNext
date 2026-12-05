const fs = require('node:fs')
const path = require('node:path')

// 供运行时公开选集候选使用。输入为已装入现行主题与路由的 HEO 源码目录。
function installRuntimeResources(runtime) {
  const copy = (source, target) => {
    const destination = path.join(runtime, target)
    fs.mkdirSync(path.dirname(destination), { recursive: true })
    fs.copyFileSync(path.join(__dirname, source), destination, fs.constants.COPYFILE_EXCL)
  }
  const configPath = path.join(runtime, 'next.config.js')
  const config = fs.readFileSync(configPath, 'utf8')
  const images = '  images: {'
  const rewrites = '      return [\n        ...langsRewrites,'
  const endRewrites = "          destination: '/:path*'\n        }\n      ]\n    },\n  headers:"
  if (![images, rewrites, endRewrites].every(marker => config.includes(marker)) ||
      config.includes('public-release/')) {
    throw new Error('HEO 配置与运行时资源适配不匹配')
  }
  copy('公开选集运行时.server.js', 'lib/db/PublicRelease.server.js')
  copy('公开选集资源路由.js', 'pages/api/public-release/[...resource].js')
  fs.writeFileSync(configPath, config
    .replace(images, images + '\n    unoptimized: true,')
    .replace(rewrites, `      return {
        beforeFiles: [
          { source: '/rss/feed.xml', destination: '/api/public-release/rss/feed.xml' },
          { source: '/rss/atom.xml', destination: '/api/public-release/rss/atom.xml' },
          { source: '/rss/feed.json', destination: '/api/public-release/rss/feed.json' },
          { source: '/llms.txt', destination: '/api/public-release/llms.txt' },
          { source: '/media/:file', destination: '/api/public-release/media/:file' }
        ],
        afterFiles: [
        ...langsRewrites,`)
    .replace(endRewrites, "          destination: '/:path*'\n        }\n        ]\n      }\n    },\n  headers:"))
}

if (require.main === module) installRuntimeResources(process.argv[2])
module.exports = { installRuntimeResources }
