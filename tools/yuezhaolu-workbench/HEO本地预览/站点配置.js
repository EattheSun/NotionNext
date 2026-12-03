
// 本地预览与工作台共用设置。现行候选是读取失败时的默认值。
export async function fetchGlobalAllData(...args) {
  const props = await fetchCandidateSiteData(...args)
  try {
    const response = await fetch('http://127.0.0.1:18763/api/site-settings', { cache: 'no-store' })
    if (!response.ok) return props
    const { TITLE, DESCRIPTION, AUTHOR } = (await response.json()).values
    return {
      ...props,
      siteInfo: { ...props.siteInfo, title: TITLE, description: DESCRIPTION },
      NOTION_CONFIG: { ...props.NOTION_CONFIG, TITLE, DESCRIPTION, AUTHOR }
    }
  } catch {
    return props
  }
}
