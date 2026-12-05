const assert = require('node:assert/strict')
const { readingStats } = require('./HEO本地预览/article-layout.js')
for (const [text, words, minutes] of [
  ['', 0, 1], ['Hello, AI！月昭', 5, 1], ['一\n\t二　three', 3, 1],
  ['😀', 2, 1], ['甲'.repeat(399), 399, 1], ['甲'.repeat(400), 400, 2],
  ['甲'.repeat(800), 800, 3]
]) assert.deepEqual(readingStats(text), { wordCount: words, readTime: minutes })
