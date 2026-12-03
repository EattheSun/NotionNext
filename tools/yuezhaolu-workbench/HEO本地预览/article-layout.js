function articleOutline(titles) {
  if (titles.length < 3) return ''
  const escape = value => value.replace(/[&<>]/g, char => ({'&':'&amp;','<':'&lt;','>':'&gt;'})[char])
  const cells = titles.map((title, index) => {
    const number = String(index + 1).padStart(2, '0')
    return '<div class="outline-cell"><span>' + number + '</span>' + escape(title) + '</div>'
  })
  return '<section class="article-outline" aria-label="本文脉络"><p>本文脉络</p><div class="outline-grid">' + cells.join('') + '</div></section>'
}

if (typeof module !== 'undefined') module.exports = { articleOutline }
