const SiteOrder = {
  items:null,
  busy:false,
  async load(){
    const request = this.request = Symbol();
    try{
      const response=await fetch('/api/articles',{cache:'no-store'});
      if(!response.ok) throw Error();
      const items=await response.json();
      if(request===this.request){this.items=items;render();}
    }catch{if(request===this.request){this.items=null;render();say('请从本地后台打开工作台以调整顺序。');}}
  },
  async move(id,target){
    if(this.busy || !target || id===target) return;
    const previous=this.items.map(a=>a.id), ids=previous.slice();
    const from=ids.indexOf(id),to=ids.indexOf(target);
    if(from<0||to<0)return;
    ids.splice(to,0,ids.splice(from,1)[0]);
    this.busy=true;
    try{
      const result=await fetch('/api/order',{method:'PUT',headers:{'Content-Type':'application/json'},body:JSON.stringify({previous,ids})});
      if(!result.ok)throw Error();
      await this.load();say('已保存官网文章顺序。');
    }catch{await this.load();say('顺序未保存，请根据最新列表重试。');}
    finally{this.busy=false;}
  },
  attach(row,id,title){
    row.className='sortRow';row.dataset.article=id;
    const handle=document.createElement('button');
    handle.className='sortGrip';handle.textContent='↕';
    handle.setAttribute('aria-label','拖动排序：'+title+'；也可使用上下方向键');
    row.append(handle);
    handle.onkeydown=e=>{
      if(!['ArrowUp','ArrowDown'].includes(e.key))return;
      e.preventDefault();const sibling=e.key==='ArrowUp'?row.previousElementSibling:row.nextElementSibling;
      this.move(id,sibling?.dataset.article);
    };
    let target=null;
    const clear=()=>{target?.classList.remove('sortOver');target=null;};
    let start=null, dragging=false, suppressClick=false;
    row.addEventListener('click',e=>{if(suppressClick){e.stopPropagation();e.preventDefault();suppressClick=false;}},true);
    row.onpointerdown=e=>{
      if(this.busy||e.button!==0)return;
      clear();start=[e.clientX,e.clientY];dragging=false;suppressClick=false;
    };
    row.onpointermove=e=>{
      if(!start||!(e.buttons&1))return;
      if(!dragging){
        if(Math.hypot(e.clientX-start[0],e.clientY-start[1])<6)return;
        dragging=true;row.setPointerCapture(e.pointerId);
      }
      const bounds=row.parentElement.getBoundingClientRect();
      if(e.clientY<bounds.top+32)row.parentElement.scrollTop-=18;
      if(e.clientY>bounds.bottom-32)row.parentElement.scrollTop+=18;
      clear();target=document.elementFromPoint(e.clientX,e.clientY)?.closest('.sortRow');target?.classList.add('sortOver');
    };
    row.onpointerup=()=>{const dest=target?.dataset.article;start=null;clear();if(dragging){suppressClick=true;dragging=false;this.move(id,dest);}};
    row.onlostpointercapture=row.onpointercancel=()=>{start=null;dragging=false;clear();};
  }
};
