const fs = require('node:fs')
const path = require('node:path')

function installRegistrationFooter(runtime) {
  const footer = path.join(runtime, 'themes/heo/components/Footer.js')
  const gongan = path.join(runtime, 'components/BeiAnGongAn.tsx')
  const footerSource = fs.readFileSync(footer, 'utf8')
  const gonganSource = fs.readFileSync(gongan, 'utf8')
  const start = 'const Footer = () => {'
  const fallback = /^(  const (BEI_AN(?:_LINK)?) = )(siteConfig\('[A-Z_]+'\) \|\| '[^']*')$/gm
  const link = [
    "              <a href={BEI_AN_LINK} className='mr-2'>",
    '                {BEI_AN}',
    '              </a>'
  ].join('\n')
  const police = "  const BEI_AN_GONGAN = siteConfig('BEI_AN_GONGAN') as string | null | undefined"
  if (!footerSource.includes(start) || !footerSource.includes(link) || [...footerSource.matchAll(fallback)].length !== 2 || !gonganSource.includes(police)) {
    throw Error('HEO 备案页脚组件与适配不匹配')
  }
  const globalImport = "import { useGlobal } from '@/lib/global'\n"
  fs.writeFileSync(footer, globalImport + footerSource
    .replace(start, start + '\n  const { NOTION_CONFIG } = useGlobal()')
    .replace(fallback, (_, prefix, key, previous) => prefix + "NOTION_CONFIG?." + key + " ?? (" + previous + ")")
    .replace(link, [
      '              {BEI_AN_LINK ? (',
      "                <a href={BEI_AN_LINK} className='mr-2'>{BEI_AN}</a>",
      '              ) : (',
      "                <span className='mr-2'>{BEI_AN}</span>",
      '              )}'
    ].join('\n')))
  fs.writeFileSync(gongan, globalImport + gonganSource.replace(police, [
    '  const { NOTION_CONFIG } = useGlobal()',
    "  const configured = NOTION_CONFIG?.BEI_AN_GONGAN",
    "  const BEI_AN_GONGAN = (configured ?? siteConfig('BEI_AN_GONGAN')) as string | null | undefined"
  ].join('\n')))
}

if (require.main === module) installRegistrationFooter(process.argv[2])
module.exports = { installRegistrationFooter }
