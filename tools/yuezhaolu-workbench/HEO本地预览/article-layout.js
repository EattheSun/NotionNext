// 与原站 lib/plugins/wordCount.js 保持一致，包括非 BMP 字符的 UTF-16 长度。
function readingStats(text) {
  const wordCount = text.replace(/\s+/g, '龘').replace(/[\x00-\xff]/g, 'm')
    .replace(/m+/g, '*').replace(/龘+/g, '').length
  return { wordCount, readTime: Math.floor(wordCount / 400) + 1 }
}

function articleOutline(titles) {
  if (titles.length < 3) return ''
  const escape = value => value.replace(/[&<>]/g, char => ({'&':'&amp;','<':'&lt;','>':'&gt;'})[char])
  const cells = titles.map((title, index) => {
    const number = String(index + 1).padStart(2, '0')
    return '<div class="outline-cell"><span>' + number + '</span>' + escape(title) + '</div>'
  })
  return '<section class="article-outline" aria-label="本文脉络"><p>本文脉络</p><div class="outline-grid">' + cells.join('') + '</div></section>'
}

function renderArticle({ body, media, statementHtml, marked, parseFragment, requireImages = false }) {
  const escape = value => String(value).replace(/[&<>"']/g, char => ({
    '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;'
  })[char])
  const allowed = new Set('p h1 h2 h3 h4 h5 h6 strong em u del blockquote ul ol li hr br pre code table thead tbody tr th td a img'.split(' '))
  const usedMedia = new Set()

  function safe(node) {
    if (node.nodeName === '#text') return escape(node.value)
    const tag = node.tagName
    if (!allowed.has(tag)) return ''
    const content = () => (node.childNodes || []).map(safe).join('')
    const attr = name => node.attrs?.find(item => item.name === name)?.value || ''
    if (tag === 'img') {
      const source = media.get(attr('src'))
      if (!source) {
        if (requireImages) throw Error('正文引用了未在所选清单中的配图')
        return ''
      }
      usedMedia.add(source)
      return '<img src="' + escape(source) + '" alt="' + escape(attr('alt')) + '">'
    }
    if (tag === 'a') {
      const href = attr('href')
      if (href.startsWith('#')) return '<a href="' + escape(href) + '">' + content() + '</a>'
      if (/^https?:\/\//i.test(href)) {
        let url
        try { url = new URL(href) } catch {}
        if (url && !url.username && !url.password && !['localhost', '127.0.0.1', '[::1]'].includes(url.hostname)) {
          return '<a href="' + escape(url.href) + '" rel="noopener noreferrer">' + content() + '</a>'
        }
      }
      return content()
    }
    if (tag === 'hr' || tag === 'br') return '<' + tag + '>'
    if (tag === 'ol' && /^\d{1,9}$/.test(attr('start'))) return '<ol start="' + attr('start') + '">' + content() + '</ol>'
    if (/^h[1-4]$/.test(tag)) return '<' + tag + '><span class="content">' + content() + '</span></' + tag + '>'
    return '<' + tag + '>' + content() + '</' + tag + '>'
  }

  const nodes = parseFragment(marked.parse(body, { breaks: true })).childNodes
  const chapters = nodes.filter(node => node.tagName === 'h2')
  const text = node => node.nodeName === '#text' ? node.value :
    allowed.has(node.tagName) ? (node.childNodes || []).map(text).join('') : ''
  const outline = articleOutline(chapters.map(text))
  const articleHtml = nodes.map(node => (node === chapters[0] ? outline : '') + safe(node)).join('')
  const searchText = nodes.map(text).join(' ').replace(/\s+/g, ' ').trim()
  return {
    ...readingStats(searchText),
    localHtml: '<div class="yuezhao-article">' + articleHtml + statementHtml + '</div>',
    searchText,
    usedMedia
  }
}

if (typeof module !== 'undefined') module.exports = { articleOutline, renderArticle, readingStats }
