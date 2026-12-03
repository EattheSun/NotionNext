
import { orderWebsiteLists } from './workbench-post-order'

// 本地预览与工作台共用设置。现行候选是读取失败时的默认值。
export async function fetchGlobalAllData(...args) {
  const props = await fetchCandidateSiteData(...args)
  try {
    const response = await fetch('http://127.0.0.1:18763/api/site-preview-config', { cache: 'no-store' })
    if (!response.ok) return props
    const { values, navigation, articleOrder } = await response.json()
    const { TITLE, DESCRIPTION, AUTHOR, HEO_POST_LIST_COVER,
      HEO_HERO_RECOMMEND_POST_TAG, HEO_HERO_RECOMMEND_POST_SORT_BY_UPDATE_TIME, POSTS_PER_PAGE, POSTS_SORT_BY, BEI_AN, BEI_AN_LINK, BEI_AN_GONGAN, CONTACT_EMAIL } = values
    const hasNavigation = Array.isArray(navigation)
    const contact = typeof CONTACT_EMAIL === 'string' ? { CONTACT_EMAIL: Buffer.from(CONTACT_EMAIL, 'utf8').toString('base64') } : {}
    const registration = Object.fromEntries(Object.entries({ BEI_AN, BEI_AN_LINK, BEI_AN_GONGAN }).filter(([, value]) => typeof value === 'string'))
    // 保留字符串 false，让 HEO siteConfig 越过旧版假值回退判断。
    const cover = ['true', 'false'].includes(HEO_POST_LIST_COVER) ? { HEO_POST_LIST_COVER } : {}
    const recommendation = {
      HEO_HERO_RECOMMEND_POST_TAG: HEO_HERO_RECOMMEND_POST_TAG ?? '推荐',
      HEO_HERO_RECOMMEND_POST_SORT_BY_UPDATE_TIME: HEO_HERO_RECOMMEND_POST_SORT_BY_UPDATE_TIME ?? 'false'
    }
    return {
      ...orderWebsiteLists(props, POSTS_SORT_BY, articleOrder),
      siteInfo: { ...props.siteInfo, title: TITLE, description: DESCRIPTION },
      ...(hasNavigation ? { customMenu: navigation } : {}),
      NOTION_CONFIG: { ...props.NOTION_CONFIG, CUSTOM_RIGHT_CLICK_CONTEXT_MENU: values.CUSTOM_RIGHT_CLICK_CONTEXT_MENU === "true", TITLE, DESCRIPTION, AUTHOR, ...cover, ...recommendation, ...registration, ...contact, POSTS_PER_PAGE: Number(POSTS_PER_PAGE ?? 12), POSTS_SORT_BY: POSTS_SORT_BY ?? "manual", ...(hasNavigation ? { CUSTOM_MENU: true } : {}) }
    }
  } catch {
    return props
  }
}
