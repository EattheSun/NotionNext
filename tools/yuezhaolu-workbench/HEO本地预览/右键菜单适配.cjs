const fs = require('node:fs')
const path = require('node:path')

// 把原组件挂在全局上下文内，使它独立于第三方插件总开关。
function installContextMenu(runtime) {
  const appPath = path.join(runtime, 'pages/_app.js')
  const pluginsPath = path.join(runtime, 'components/ExternalPlugins.js')
  const app = fs.readFileSync(appPath, 'utf8')
  const plugins = fs.readFileSync(pluginsPath, 'utf8')
  const end = '</GlobalContextProvider>'
  const original = '{CUSTOM_RIGHT_CLICK_CONTEXT_MENU && <CustomContextMenu {...props} />}'
  const mount = '{pageProps?.NOTION_CONFIG?.CUSTOM_RIGHT_CLICK_CONTEXT_MENU === true && <WorkbenchContextMenu {...pageProps} />}'
  if (!app.includes(end) || !fs.existsSync(path.join(runtime, 'components/CustomContextMenu.js'))) {
    throw Error('HEO 缺少右键菜单组件或全局上下文')
  }
  if (!app.includes(mount)) {
    const declaration = "const WorkbenchContextMenu = dynamic(() => import('@/components/CustomContextMenu'), { ssr: false })"
    if (!app.includes("import dynamic from 'next/dynamic'")) throw Error('HEO 动态组件入口有变更')
    fs.writeFileSync(appPath, app.replace(end, mount + '\n    ' + end) + '\n' + declaration + '\n')
  }
  if (plugins.includes(original)) fs.writeFileSync(pluginsPath, plugins.replace(original, ''))
}

module.exports = { installContextMenu }
