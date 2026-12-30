"use strict";

// “拆分 PSD”浮窗。左侧选拆法，右侧列出会得到的文件夹与图层。
function createPsdExport($,{current,ready,closeOnBackdrop,report}){
  const dialog=$("psdDialog"),tree=$("psdTree"),depth=$("psdDepth"),size=$("psdSize"),shape=$("psdShape");
  const save=$("psdSave"),status=$("psdStatus"),bar=$("psdProgress"),count=$("psdCount"),note=$("psdClipNote");
  let session=null;

  function outputSize(k){return Nibelle.outputSize(session.scene,k);}
  function replan(){
    session.plan=PsdSplit.plan(LayerStack.forScene(session.scene),
      {depth:depth.value,merged:session.merged,keepShape:shape.value==="keep"});
    const {parts,folders,skipped}=session.plan;
    session.selected=null;
    count.textContent=parts.length+" 个图层"+(folders.length?"，"+folders.length+" 个文件夹":"");
    const related=parts.filter(part=>part.clipName),clipped=parts.filter(part=>part.clip);
    shape.closest(".psd-field").hidden=!related.length;
    note.textContent=shape.value!=="keep"?"超出底层的部分会被裁掉，PSD 里不再有剪贴关系。":
      clipped.length+" 个图层保留完整形状，在 PSD 里剪贴到下方图层。导入 Cubism 后，请检查这些图层的剪贴设置。";
    $("psdSkipped").hidden=!skipped.length;
    drawTree();
    update();
  }
  function drawTree(){
    const scroll=tree.scrollTop,rows=[];
    session.rows=new Map();
    function add(entry,level){
      const row=document.createElement("li");
      row.style.setProperty("--level",level);
      row.className=entry.kind;
      const name=document.createElement("span");
      name.className="psd-name";name.textContent=name.title=entry.name;
      row.append(name);
      const tags=[];
      if(!entry.visible)tags.push("隐藏");
      if(entry.clip)tags.push("剪贴到 "+entry.clip.base.name);
      if(tags.length){
        const tag=document.createElement("small");
        tag.textContent=tags.join("，");row.append(tag);
      }
      if(entry.kind==="folder"||entry.canSplit){
        const toggle=document.createElement("button");
        const merged=entry.kind==="part";
        toggle.type="button";toggle.textContent=merged?"拆开":"合并";
        toggle.title=merged?"按里面的部件拆成多层":"把整个文件夹合成一层";
        toggle.disabled=!!session.job||depth.value!=="parts";
        toggle.hidden=depth.value!=="parts";
        toggle.setAttribute("aria-label",toggle.textContent+" "+entry.name);
        toggle.onclick=()=>{
          if(merged)session.merged.delete(entry.address);else session.merged.add(entry.address);
          replan();
        };
        row.append(toggle);
      }
      session.rows.set(entry,row);
      rows.push(row);
    }
    // The list reads like Photoshop's panel, with the topmost layer first.
    const visit=(list,level)=>{
      for(const entry of [...list].reverse()){
        add(entry,level);
        if(entry.kind==="folder")visit(entry.children,level+1);
      }
    };
    visit(session.plan.tree,0);
    tree.replaceChildren(...rows);
    tree.scrollTop=scroll;
  }
  function update(error=""){
    if(!session)return;
    const busy=!!session.job,[w,h]=outputSize(Number(size.value)),fits=Nibelle.fitsCanvas(w,h);
    for(const option of size.options){
      const [width,height]=outputSize(Number(option.value));
      option.textContent=option.value+"×（"+width+" × "+height+"）";
      option.disabled=!Nibelle.fitsCanvas(width,height);
    }
    depth.disabled=size.disabled=shape.disabled=busy;
    for(const button of tree.querySelectorAll("button"))button.disabled=busy;
    save.disabled=busy||!fits||!session.plan.parts.length;
    save.querySelector("span").textContent=busy?"正在拆分…":"保存 PSD";
    bar.hidden=!busy;
    if(error){status.textContent=error;status.dataset.kind="error";}
    else if(!busy&&!fits){status.textContent="尺寸超出导出上限";status.dataset.kind="error";}
    else if(!session.result){status.textContent="";delete status.dataset.kind;}
  }
  function mark(entry){
    session.selected?.removeAttribute("aria-current");
    session.selected=session.rows.get(entry)??null;
    session.selected?.setAttribute("aria-current","step");
    session.selected?.scrollIntoView({block:"nearest"});
  }

  async function build(job){
    const {scene,plan}=session,{signal}=job.controller,k=Number(size.value);
    const stack=LayerStack.forScene(scene),[width,height]=outputSize(k);
    const matrix=new DOMMatrix().scale(width/scene.width,height/scene.height);
    const total=plan.parts.length;
    const owners=[...new Set(plan.parts.filter(part=>part.clip).map(part=>part.clip.owner))];
    let whole=null;
    const encoder=job.encoder=new PsdEncoder();
    try{
      // Read each state before the first wait, so later edits cannot mix into this file.
      const states=new Map(plan.parts.map(part=>[part,PsdSplit.stateFor(stack,part)]));
      const picture=PsdSplit.pictureState(stack);
      if(owners.length)whole=await StudioGpu.open(await PsdSplit.unclippedSource(session.source,owners),session.name);
      signal.throwIfAborted();
      await encoder.send("begin",{width,height});
      let done=0,empty=0;
      const pending=new Set();
      async function paint(entry,shown,basis){
        const box=PsdSplit.boundsOf(entry);
        let [l,t,r,b]=box?Nibelle.box(matrix,box[0],box[1],box[2]-box[0],box[3]-box[1]):[0,0,0,0];
        l=Math.max(0,Math.floor(l)-2);t=Math.max(0,Math.floor(t)-2);
        r=Math.min(width,Math.ceil(r)+2);b=Math.min(height,Math.ceil(b)+2);
        if(r<=l||b<=t){empty++;return;}
        const view=new DOMMatrix().translate(-l,-t).multiply(matrix);
        const bitmap=await StudioGpu.renderBitmap(entry.clip?whole:scene,r-l,b-t,view,states.get(entry),{priority:"thumbnail",signal});
        const args={bitmap,x:l,y:t,name:entry.name,plain:entry.items[0].node.a.id??"",
          clip:!!entry.clip,visible:entry.visible,shown,basis};
        const encoded=encoder.send("layer",args,[bitmap]).then(result=>{if(result.empty)empty++;});
        pending.add(encoded);encoded.finally(()=>pending.delete(encoded)).catch(()=>{});
        // Painting is faster than packing. Keep only a few layers in flight.
        if(pending.size>2)await Promise.race(pending);
      }
      async function visit(list,shown){
        for(const [index,entry] of list.entries()){
          signal.throwIfAborted();
          if(entry.kind==="folder"){
            const fields={name:entry.name,plain:entry.item.node.a.id??"",visible:entry.visible};
            await encoder.send("folder",{...fields,name:"</Layer group>",plain:"</Layer group>",visible:true,type:3});
            await visit(entry.children,shown&&entry.visible);
            await encoder.send("folder",{...fields,type:1});
            continue;
          }
          job.step(++done,total,entry);
          await paint(entry,shown&&entry.visible,list[index+1]?.clip?.base===entry);
        }
      }
      await visit(plan.tree,true);
      await Promise.all(pending);
      job.step(total,total,null);
      const reference=await StudioGpu.renderBitmap(scene,width,height,matrix,picture,{priority:"thumbnail",signal});
      return {...await encoder.send("finish",{reference},[reference]),empty,k};
    }finally{
      encoder.close();
      if(whole)StudioGpu.release(whole);
    }
  }
  function download(blob,name,k){
    const link=document.createElement("a"),url=URL.createObjectURL(blob);
    link.href=url;link.download=name.replace(/\.[^.]*$/,"")+"-拆分"+(k===1?"":"@"+k+"x")+".psd";link.click();
    setTimeout(()=>URL.revokeObjectURL(url),60000);
    return link.download;
  }
  function summary({blob,check,empty},filename){
    const same=check.painted?100*(1-check.different/check.painted):100;
    const percent=same===100?"100":Math.min(99.99,Math.floor(same*100)/100).toFixed(2);
    return "已保存 "+filename+"（"+(blob.size/1048576).toFixed(1)+" MB）。图层叠合后，"+percent+"% 的像素与画面一致。"+
      (empty?"有 "+empty+" 个空白部件已略过。":"");
  }
  async function run(){
    if(!session||session.job||save.disabled)return;
    const mine=session,job=session.job={controller:new AbortController(),encoder:null,
      step(done,total,entry){
        if(session!==mine)return;
        bar.max=total;bar.value=done-1;
        status.textContent=entry?"正在拆分 "+done+" / "+total+"："+entry.name:"正在写入文件并核对…";
        if(entry)mark(entry);else bar.removeAttribute("value");
      }};
    session.result=null;
    delete status.dataset.kind;
    update();
    try{
      const result=await build(job);
      if(session!==mine)return;
      const filename=download(result.blob,mine.name,result.k);
      mine.result=result;mine.job=null;
      status.textContent=summary(result,filename);status.dataset.kind="done";
      update();
    }catch(error){
      if(session!==mine||error?.name==="AbortError")return;
      mine.job=null;
      update("拆分失败，"+StudioGpu.message(error));
    }finally{
      if(session===mine)mark(null);
    }
  }
  function stop(){
    session?.job?.controller.abort();
    session?.job?.encoder?.close();
    session=null;
    tree.replaceChildren();
  }

  $("splitPsd").onclick=()=>{
    if(!ready())return;
    stop();
    const {scene,name,source}=current();
    session={scene,name,source,merged:new Set(),plan:null,rows:new Map(),selected:null,job:null,result:null};
    depth.value="parts";shape.value="keep";
    try{replan();}
    catch(error){stop();report("无法拆分，"+StudioGpu.message(error));return;}
    if(size.selectedOptions[0]?.disabled)size.value="1";
    update();
    tree.scrollTop=0;
    dialog.showModal();
  };
  depth.onchange=shape.onchange=()=>{session.result=null;replan();};
  size.onchange=()=>{session.result=null;update();};
  save.onclick=run;
  dialog.onclose=()=>{if(!dialog.open)stop();};
  closeOnBackdrop(dialog,()=>!session?.job);
  return {
    get open(){return dialog.open;},
    close(){if(dialog.open)dialog.close();}
  };
}
