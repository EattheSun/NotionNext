(async function(){
 const response=await fetch('layout.json');
 if(!response.ok) throw Error('无法读取文稿');
 const manifest=await response.json(), article=manifest.articles[0];
 const media=new Map(article.attachments.filter(a=>/^\/preview-media\/[a-f0-9]{64}$/.test(a.url)).map(a=>[a.source,a.url]));
 const template=document.createElement('template');
 template.innerHTML=marked.parse(article.body,{breaks:true});
 const allowed=new Set('p h1 h2 h3 h4 h5 h6 strong em del u blockquote ul ol li hr br pre code table thead tbody tr th td a img'.split(' '));
 function append(node,parent){
  if(node.nodeType===3){parent.append(node.textContent);return}
  if(!allowed.has(node.localName))return;
  const child=document.createElement(node.localName);
  if(node.localName==='img'){
   const src=media.get(node.getAttribute('src'));if(!src)return;
   child.src=src;child.alt=node.getAttribute('alt')||'';
  }
  if(node.localName==='ol' && node.hasAttribute('start'))child.start=node.start;
  if(node.localName==='a' && /^(https?:\/\/|#)/i.test(node.getAttribute('href')||''))child.href=node.getAttribute('href');
  const contents=/^h[1-3]$/.test(node.localName)?document.createElement('span'):child;
  if(contents!==child){contents.className='content';child.append(contents)}
  for(const item of node.childNodes)append(item,contents);
  parent.append(child);
 }
 const body=document.querySelector('article');
 body.replaceChildren();
 for(const item of template.content.childNodes)append(item,body);
 const chapters=Array.from(body.children).filter(node=>node.localName==='h2');
 body.insertAdjacentHTML('beforeend',manifest.statementHtml);
 if(chapters.length)chapters[0].insertAdjacentHTML('beforebegin',articleOutline(chapters.map(node=>node.textContent)));
})().catch(()=>document.querySelector('article').textContent='文稿加载失败，请刷新。');
