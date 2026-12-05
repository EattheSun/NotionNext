import Slug from '@/pages/[prefix]'
import {fetchGlobalAllData} from '@/lib/db/SiteDataApi'

import Head from 'next/head'
export default function Preview(props){return <><Head><link rel='stylesheet' href='/workbench-article.css'/></Head><Slug {...props}/></>}

const root='http://127.0.0.1:18763'

export async function getServerSideProps({params,res}){
  const {id,version}=params
  if(!/^[a-f0-9-]{36}$/.test(id)||!/^[a-f0-9]{64}$/.test(version))return {notFound:true}
  const response=await fetch(root+'/preview/'+id+'/v/'+version+'/layout.json')
  if(!response.ok)return {notFound:true}
  const manifest=await response.json()
  if(manifest.version!==version||manifest.scope!=='local-preview'||manifest.schemaVersion!==1)return {notFound:true}
  const article=manifest.articles.find(a=>a.id===id)
  if(!article)return {notFound:true}
  const media=new Map(article.attachments.filter(a=>/^\/preview-media\/[a-f0-9]{64}$/.test(a.url)).map(a=>[a.source,root+a.url]))
  const {marked}=await import('marked')
  const {parseFragment}=require('parse5')
  const {renderArticle}=require('../../../article-layout.js')
  const {localHtml,wordCount,readTime}=renderArticle({body:article.body,media,statementHtml:manifest.statementHtml,marked,parseFragment})
  const props=await fetchGlobalAllData()
  delete props.allPages
  res.setHeader('Cache-Control','private, no-store')
  res.setHeader('X-Robots-Tag','noindex, nofollow')
  return {props:{...props,post:{id,title:article.title,slug:'workbench/'+id+'/'+version,type:'Post',status:'Published',localHtml,wordCount,readTime,tags:[],tagItems:[],ext:{}}}}
}
