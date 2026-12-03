import Slug from '@/pages/[prefix]'
import {fetchGlobalAllData} from '@/lib/db/SiteDataApi'

import Head from 'next/head'
export default function Preview(props){return <><Head><link rel='stylesheet' href='/workbench-article.css'/></Head><Slug {...props}/></>}

const root='http://127.0.0.1:18763'
function escape(value){return value.replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]))}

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
  const allowed=new Set('p h1 h2 h3 h4 h5 h6 strong em u del blockquote ul ol li hr br pre code table thead tbody tr th td a img'.split(' '))
  function safe(node){
    if(node.nodeName==='#text')return escape(node.value)
    const tag=node.tagName
    const content=()=> (node.childNodes||[]).map(safe).join('')
    if(!tag)return content()
    if(!allowed.has(tag))return ''
    const attr=name=>node.attrs?.find(a=>a.name===name)?.value||''
    if(tag==='img')return media.has(attr('src'))?'<img src="'+media.get(attr('src'))+'" alt="'+escape(attr('alt'))+'">':''
    if(tag==='a'){
      const href=attr('href')
      return /^(https?:\/\/|#)/i.test(href)?'<a href="'+escape(href)+'" rel="noopener noreferrer">'+content()+'</a>':content()
    }
    if(tag==='hr'||tag==='br')return '<'+tag+'>'
    if(tag==='ol')return '<ol'+ (/^[0-9]{1,9}$/.test(attr('start'))?' start="'+attr('start')+'"':'')+'>'+content()+'</ol>'
    if(/^h[1-4]$/.test(tag))return '<'+tag+'><span class="content">'+content()+'</span></'+tag+'>'
    return '<'+tag+'>'+content()+'</'+tag+'>'
  }
  const {articleOutline}=require('../../../article-layout.js')
  const nodes=parseFragment(marked.parse(article.body,{breaks:true})).childNodes
  const chapters=nodes.filter(node=>node.tagName==='h2')
  const titleText=node=>node.value??(node.childNodes||[]).map(titleText).join('')
  const outline=articleOutline(chapters.map(titleText))
  const body='<div class="yuezhao-article">'+nodes.map(node=>(node===chapters[0]?outline:'')+safe(node)).join('')+manifest.statementHtml+'</div>'
  const props=await fetchGlobalAllData()
  delete props.allPages
  res.setHeader('Cache-Control','private, no-store')
  res.setHeader('X-Robots-Tag','noindex, nofollow')
  return {props:{...props,post:{id,title:article.title,slug:'workbench/'+id+'/'+version,type:'Post',status:'Published',localHtml:body,tags:[],tagItems:[],ext:{}}}}
}
