/* 让桌面下拉菜单和手机折叠菜单分别遵循子链接的窗口设置。 */
const fs = require('node:fs')
const path = require('node:path')

function navigationComponentChanges(runtime) {
  return ['MenuItemDrop.js', 'MenuItemCollapse.js'].map(component => {
    const filename = path.join(runtime, 'themes/heo/components', component)
    const source = fs.readFileSync(filename, 'utf8')
    const inheritedTarget = 'href={sLink.href} target={link?.target}'
    if (!source.includes(inheritedTarget)) throw Error('HEO 子菜单组件与导航适配不匹配')
    return [filename, source.replace(inheritedTarget, 'href={sLink.href} target={sLink.target ?? link?.target}')]
  })
}

function applyNavigationComponents(runtime) {
  for (const [filename, content] of navigationComponentChanges(runtime)) fs.writeFileSync(filename, content)
}

if (require.main === module) applyNavigationComponents(process.argv[2])
module.exports = { navigationComponentChanges }
