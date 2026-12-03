const fs = require('node:fs')
const path = require('node:path')

function installContactEmail(runtime) {
  const socialFile = path.join(runtime, 'themes/heo/components/SocialButton.js')
  const mailFile = path.join(runtime, 'lib/plugins/mailEncrypt.js')
  const social = fs.readFileSync(socialFile, 'utf8')
  const mail = fs.readFileSync(mailFile, 'utf8')
  const readEmail = "  const CONTACT_EMAIL = siteConfig('CONTACT_EMAIL')"
  const makeLink = '    emailIcon.current.href = `mailto:${email}`'
  if (!social.includes(readEmail) || !mail.includes(makeLink)) {
    throw Error('HEO 联系邮箱组件与适配不匹配')
  }
  fs.writeFileSync(socialFile, "import { useGlobal } from '@/lib/global'\n" + social.replace(readEmail, [
    '  const { NOTION_CONFIG } = useGlobal()',
    '  const CONTACT_EMAIL = NOTION_CONFIG?.CONTACT_EMAIL ?? siteConfig("CONTACT_EMAIL")'
  ].join('\n')))
  fs.writeFileSync(mailFile, mail.replace(makeLink, [
    "    const domainStart = email.lastIndexOf('@')",
    "    const local = encodeURIComponent(email.slice(0, domainStart))",
    "    emailIcon.current.href = 'mailto:' + local + email.slice(domainStart)"
  ].join('\n')))
}

if (require.main === module) installContactEmail(process.argv[2])
module.exports = { installContactEmail }
