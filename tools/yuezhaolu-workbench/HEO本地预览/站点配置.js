
// 本地预览与工作台共用设置。现行候选是读取失败时的默认值。
export async function fetchGlobalAllData(...args) {
  const props = await fetchCandidateSiteData(...args)
  try {
    const response = await fetch('http://127.0.0.1:18763/api/site-settings', { cache: 'no-store' })
    if (!response.ok) return props
    const { TITLE, DESCRIPTION, AUTHOR, HEO_POST_LIST_COVER } = (await response.json()).values
    // 保留字符串 false，让 HEO siteConfig 越过旧版假值回退判断。
    const cover = ['true', 'false'].includes(HEO_POST_LIST_COVER) ? { HEO_POST_LIST_COVER } : {}
    return {
      ...props,
      siteInfo: { ...props.siteInfo, title: TITLE, description: DESCRIPTION },
      NOTION_CONFIG: { ...props.NOTION_CONFIG, TITLE, DESCRIPTION, AUTHOR, ...cover }
    }
  } catch {
    return props
  }
}
