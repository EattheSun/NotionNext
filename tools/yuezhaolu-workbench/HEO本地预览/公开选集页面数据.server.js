import { readPublicSnapshot } from './PublicRelease.server'
import { orderWebsiteLists } from './workbench-post-order'
import { countWords } from '../plugins/wordCount'

export const loadSnapshot = readPublicSnapshot
export const getPostBlocks = async () => null

function options(values) {
  const counts = new Map()
  for (const value of values.filter(Boolean)) counts.set(value, (counts.get(value) || 0) + 1)
  return [...counts].map(([name, count]) => ({ name, color: 'gray', count }))
}

const fallbackMenu = [
  ['首页', '/'], ['归档', '/archive'], ['分类', '/category'], ['标签', '/tag'],
  ['搜索', '/search'], ['关于', '/about'], ['订阅', '/subscribe']
].map(([name, href]) => ({ name, href, to: href, show: true, target: '_self' }))

export async function fetchGlobalAllData({ snapshot = loadSnapshot() } = {}) {
  const { records, site, releaseId } = snapshot
  const allPages = records.map(({ localHtml, searchText, ...meta }) => meta)
  const posts = allPages.filter(page => page.type === 'Post' && page.status === 'Published')
  const menu = site.navigation ?? fallbackMenu
  const props = orderWebsiteLists({ allPages, allNavPages: allPages }, site.postsSortBy ?? 'manual')
  const latestPosts = orderWebsiteLists({ allPages: posts, allNavPages: [] }, 'date').allPages.slice(0, 6)
  return {
    ...props,
    releaseId,
    postCount: posts.length,
    latestPosts,
    categoryOptions: options(posts.map(post => post.category)),
    tagOptions: options(posts.flatMap(post => post.tags || [])),
    customMenu: menu,
    customNav: menu,
    notice: site.notice ? { plainText: site.notice } : null,
    siteInfo: {
      title: site.title, description: site.description, link: site.origin,
      pageCover: '/images/yuezhao/home-hero-bg-v1.png',
      icon: '/images/yuezhao/logo/favicon-256.png'
    },
    NOTION_CONFIG: {
      THEME: 'heo', TITLE: site.title, DESCRIPTION: site.description, AUTHOR: site.author, LINK: site.origin,
      HEO_POST_LIST_COVER: String(site.showPostCover ?? true),
      HEO_HERO_RECOMMEND_POST_TAG: site.heroRecommendTag ?? '推荐',
      HEO_HERO_RECOMMEND_POST_SORT_BY_UPDATE_TIME: String(site.heroRecommendSortByUpdated ?? false),
      POSTS_PER_PAGE: site.postsPerPage ?? 12, POSTS_SORT_BY: site.postsSortBy ?? 'manual',
      BEI_AN: site.beiAn ?? '', BEI_AN_LINK: site.beiAnLink ?? '', BEI_AN_GONGAN: site.beiAnGongAn ?? '',
      CUSTOM_RIGHT_CLICK_CONTEXT_MENU: site.customRightClickMenu === true,
      CONTACT_EMAIL: Buffer.from(site.contactEmail ?? '', 'utf8').toString('base64'),
      ...(site.bio === undefined ? {} : { BIO: site.bio }),
      CUSTOM_MENU: true
    }
  }
}

export async function resolvePostProps({ prefix, slug, suffix }) {
  const route = '/' + [prefix, slug, ...(suffix || [])].filter(Boolean).join('/')
  const snapshot = loadSnapshot()
  const props = await fetchGlobalAllData({ snapshot })
  delete props.allPages
  const { site, records } = snapshot
  const about = site.aboutPage
  if (about && (route === '/article/' + about.id || route === '/article/' + about.id.replaceAll('-', ''))) {
    const inner = about.html.match(/<main [^>]*>([\s\S]*?)<\/main>/)
    if (!inner) throw new Error('独立关于页正文缺失')
    return { ...props, post: null, originalAbout: { id: about.id, html: inner[1] } }
  }
  let post = records.find(row => row.href === route || row.aliases?.includes(route))
  if (!post && route === '/about') post = records.find(row => row.slug === 'notes/about')
  if (!post && route === '/subscribe') {
    const body = site.subscriptionHtml ?? '<a href="/rss/feed.xml">RSS 订阅</a>'
    post = { id: 'subscribe', type: 'Page', title: '订阅月昭录', slug: 'subscribe', href: route,
      localHtml: '<article><h1>订阅月昭录</h1>' + body + '</article>' }
  }
  if (post?.type === 'Post' && typeof post.searchText === 'string' &&
      (!Number.isInteger(post.wordCount) || !Number.isInteger(post.readTime))) {
    post = { ...post, ...countWords(post.searchText) }
  }
  return { ...props, post: post || null }
}

export function findPublishedPosts(posts, keyword, snapshot) {
  const term = keyword.trim().toLowerCase()
  const body = new Map(snapshot.records.map(({ id, searchText }) => [id, searchText]))
  return posts.filter(post => {
    const text = [post.title, post.summary, post.category, ...(post.tags || []), body.get(post.id)]
    return text.join(' ').toLowerCase().includes(term)
  }).map(post => ({ ...post, results: [post.summary] }))
}
