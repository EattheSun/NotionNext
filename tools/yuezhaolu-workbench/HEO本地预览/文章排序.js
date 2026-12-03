function publishTime(page) {
  const day = page.publishDay || String(page.publishDate || '').slice(0, 10)
  const time = Date.parse(day)
  return Number.isFinite(time) ? time : -Infinity
}

function orderWebsiteLists(props, mode, manualOrder = []) {
  const rank = new Map(manualOrder.map((id, index) => [id, index]))
  const order = pages => {
    const result = [...pages]
    if (rank.size) result.sort((a, b) => (rank.get(a.id) ?? rank.size) - (rank.get(b.id) ?? rank.size))
    if (mode === 'date') {
      result.sort((a, b) => {
        const left = publishTime(a)
        const right = publishTime(b)
        return left === right ? 0 : right > left ? 1 : -1
      })
    }
    return result
  }
  return { ...props, allPages: order(props.allPages), allNavPages: order(props.allNavPages) }
}

module.exports = { orderWebsiteLists }
