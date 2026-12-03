import { getServerSideSitemap } from 'next-sitemap'
import { fetchGlobalAllData } from '@/lib/db/SiteDataApi'

export async function getServerSideProps(context) {
  const { siteInfo, allPages } = await fetchGlobalAllData()
  const paths = new Set(['/', '/archive', '/category', '/tag', '/search', '/rss/feed.xml'])
  for (const page of allPages) paths.add(page.href)
  return getServerSideSitemap(context, [...paths].map(path => ({ loc: new URL(path, siteInfo.link).href })))
}

export default function Sitemap() { return null }
