"use strict";

// Decides which layers a drawing becomes. Nothing here renders.
//
// A named group that holds other named groups becomes a PSD folder. Every other
// named group becomes one merged layer, because Live2D imports one part per layer.
// Unnamed paint between two parts is collected, so the stacking order survives.
const PsdSplit=(()=>{
  const isGroup=item=>["g","paintLayer"].includes(item.node.type);
  const named=item=>isGroup(item)&&!!(item.node.label||item.node.a.id);
  const holdsParts=item=>item.children.some(child=>isGroup(child)&&(named(child)||holdsParts(child)));

  // These act on the finished group, so its members cannot be painted separately.
  function sealed(item){
    const {node}=item;
    return node.a["data-psd"]==="merge"||!!node.clip||!!node.mask||!!node.alphaBase||
      Nibelle.opacity(node.a.opacity)<1||!!node.edgeBlur||(node.bindings?.length??0)>0||
      item.children.some(child=>child.node.type==="adjustmentLayer");
  }
  // The nearest clipTo on the part or around it. An inner clip stays in the pixels.
  function clipOf(item){
    for(let p=item;p;p=p.parent)if(p.node.geometryBase)return {owner:p,base:p.node.geometryBase};
    return null;
  }

  // depth: "parts" follows every named group, "groups" stops at the first level.
  // merged: addresses of folders the user asked to keep as a single layer.
  function plan(stack,{depth="parts",merged=new Set(),keepShape=true}={}){
    const names=new Map(),partOf=new Map(),parts=[],folders=[];
    const unique=name=>{
      const clean=name.replace(/\s+/g," ").trim()||"图层",used=names.get(clean)??0;
      names.set(clean,used+1);
      if(!used)return clean;
      const next=clean+" "+(used+1);
      return names.has(next)?unique(clean):(names.set(next,1),next);
    };
    function claim(item,part){partOf.set(item.node,part);item.children.forEach(child=>claim(child,part));}
    function addPart(items,name,parent,canSplit=false){
      const part={kind:"part",items,name:unique(name),parent,canSplit,
        address:items[0].address,visible:items.some(item=>item.visible),clip:null};
      for(const item of items)claim(item,part);
      parts.push(part);
      return part;
    }
    function walk(item,parent){
      const out=[];let loose=[];
      const flush=()=>{
        if(loose.length)out.push(addPart(loose,parent?parent.name+"（零散笔画）":"零散笔画",parent));
        loose=[];
      };
      for(const child of item.children){
        const group=isGroup(child);
        if(child.node.type==="adjustmentLayer")continue;
        // An unnamed wrapper only carries a clip or a transform for the parts inside it.
        if(group&&!named(child)&&holdsParts(child)&&!sealed(child)&&depth==="parts"){
          flush();out.push(...walk(child,parent));continue;
        }
        if(!named(child)){loose.push(child);continue;}
        flush();
        const splittable=holdsParts(child)&&!sealed(child);
        if(depth==="parts"&&splittable&&!merged.has(child.address)){
          const folder={kind:"folder",item:child,name:unique(child.name),parent,visible:child.visible,
            address:child.address,children:[]};
          folders.push(folder);
          folder.children=walk(child,folder);
          out.push(folder);
        }else out.push(addPart([child],child.name,parent,splittable));
      }
      flush();
      return out;
    }
    const tree=walk(stack.root,null);

    // A PSD clip reaches only the unclipped layer directly below the clipped run,
    // inside the same folder. Any other clip is painted into the pixels.
    function link(list){
      let base=null;
      for(const entry of list){
        if(entry.kind==="folder"){base=null;link(entry.children);continue;}
        const found=entry.items.length===1?clipOf(entry.items[0]):null;
        const target=found&&partOf.get(found.base);
        if(target&&target!==entry){
          entry.clipName=target.name;
          if(keepShape&&target===base&&found.owner.node.a.id&&entry.visible<=target.visible)
            entry.clip={base:target,owner:found.owner.node.a.id};
        }
        if(!entry.clip)base=entry;
      }
    }
    link(tree);
    return {tree,parts,folders,skipped:[...stack.items.values()].filter(item=>item.node.type==="adjustmentLayer")};
  }

  // Eye settings apply, while solo mode and the paint-role switches do not.
  // (A thumbnail state would be simpler, but it drops soft edges.)
  function stateWith(stack,wanted){
    const {order,bypass,enable,dependencyVisible,dependencyHidden}=JSON.parse(stack.renderState());
    const hidden=[],visible=[];
    for(const item of stack.items.values()){
      const on=wanted(item);
      if(on!==item.authoredPaintVisible)(on?visible:hidden).push(item.address);
    }
    return JSON.stringify({hidden,visible,order,bypass,enable,dependencyVisible,dependencyHidden});
  }
  // One part alone, on transparency. Layers switched off are painted too, and the
  // PSD keeps them hidden.
  function stateFor(stack,part){
    const own=new Set(part.items),path=new Set();
    for(let p=part.items[0].parent;p;p=p.parent)path.add(p);
    const single=part.items.length===1;
    return stateWith(stack,item=>{
      if(own.has(item))return single||item.visible;
      if(path.has(item))return true;
      // Siblings along the way hide their whole subtree. The rest keeps its own setting.
      return path.has(item.parent)?false:item.visible;
    });
  }
  const pictureState=stack=>stateWith(stack,item=>item.visible);

  // Document-space box of a part. Paint bounds already include brush and blur margins.
  function boundsOf(part){
    let box=null;
    for(const item of part.items){
      const b=item.node.paintBounds;
      if(!(b.w>0&&b.h>0))continue;
      const [l,t,r,o]=Nibelle.box(LayerModel.worldMatrix(item),b.x,b.y,b.w,b.h);
      box=box?[Math.min(box[0],l),Math.min(box[1],t),Math.max(box[2],r),Math.max(box[3],o)]:[l,t,r,o];
    }
    return box;
  }

  // ---- A second copy of the drawing in which chosen groups are no longer clipped ----
  const NIB="urn:nibelle:paint:2";
  function unclip(svg,ids){
    const doc=new DOMParser().parseFromString(svg,"image/svg+xml");
    if(doc.querySelector("parsererror"))throw Error("无法读取画稿内容");
    for(const id of ids){
      const node=doc.getElementById(id);
      if(!node)throw Error("找不到图层 "+id);
      node.removeAttributeNS(NIB,"clipTo");
    }
    return new XMLSerializer().serializeToString(doc);
  }
  async function inflate(bytes){
    const stream=new Blob([bytes]).stream().pipeThrough(new DecompressionStream("deflate-raw"));
    return new Uint8Array(await new Response(stream).arrayBuffer());
  }
  async function readZip(buffer){
    const view=new DataView(buffer),bytes=new Uint8Array(buffer),entries=[];
    let end=buffer.byteLength-22;
    while(end>=0&&view.getUint32(end,true)!==0x06054b50)end--;
    if(end<0)throw Error("画稿文件不完整");
    let at=view.getUint32(end+16,true);
    for(let n=view.getUint16(end+10,true);n>0;n--){
      if(view.getUint32(at,true)!==0x02014b50)throw Error("画稿文件不完整");
      const method=view.getUint16(at+10,true),crc=view.getUint32(at+16,true),size=view.getUint32(at+20,true);
      const nameLength=view.getUint16(at+28,true),local=view.getUint32(at+42,true);
      const name=new TextDecoder().decode(bytes.subarray(at+46,at+46+nameLength));
      const start=local+30+view.getUint16(local+26,true)+view.getUint16(local+28,true);
      const packed=bytes.subarray(start,start+size);
      if(method!==0&&method!==8)throw Error("画稿使用了不支持的压缩方式");
      entries.push({name,crc,data:method?await inflate(packed):packed});
      at+=46+nameLength+view.getUint16(at+30,true)+view.getUint16(at+32,true);
    }
    return entries;
  }
  let crcTable=null;
  function crc32(bytes){
    crcTable??=Uint32Array.from({length:256},(_,n)=>{
      for(let k=0;k<8;k++)n=n&1?0xedb88320^(n>>>1):n>>>1;
      return n;
    });
    let crc=~0;
    for(let i=0;i<bytes.length;i++)crc=crcTable[(crc^bytes[i])&255]^(crc>>>8);
    return ~crc>>>0;
  }
  function writeZip(entries){
    const chunks=[],central=[];let offset=0;
    for(const {name,data,crc} of entries){
      const label=new TextEncoder().encode(name);
      const local=new DataView(new ArrayBuffer(30)),record=new DataView(new ArrayBuffer(46));
      local.setUint32(0,0x04034b50,true);record.setUint32(0,0x02014b50,true);
      record.setUint16(4,20,true);
      for(const [view,at] of [[local,4],[record,6]]){
        view.setUint16(at,20,true);view.setUint16(at+2,0x800,true);view.setUint16(at+8,0x21,true);
        view.setUint32(at+10,crc,true);view.setUint32(at+14,data.length,true);view.setUint32(at+18,data.length,true);
        view.setUint16(at+22,label.length,true);
      }
      record.setUint32(42,offset,true);
      chunks.push(local.buffer,label,data);central.push(record.buffer,label);
      offset+=30+label.length+data.length;
    }
    const size=central.reduce((sum,part)=>sum+part.byteLength,0),end=new DataView(new ArrayBuffer(22));
    end.setUint32(0,0x06054b50,true);end.setUint16(8,entries.length,true);end.setUint16(10,entries.length,true);
    end.setUint32(12,size,true);end.setUint32(16,offset,true);
    return new Blob([...chunks,...central,end.buffer]).arrayBuffer();
  }
  async function unclippedSource(source,ids){
    if(typeof source==="string")return unclip(source,ids);
    const buffer=source instanceof ArrayBuffer?source:await new Blob([source]).arrayBuffer();
    if(new DataView(buffer).getUint32(0,true)!==0x04034b50)return unclip(new TextDecoder().decode(buffer),ids);
    const entries=(await readZip(buffer)).filter(entry=>entry.name!=="preview.png");
    const scene=entries.find(entry=>entry.name==="scene.svg");
    if(!scene)throw Error("画稿里没有 scene.svg");
    scene.data=new TextEncoder().encode(unclip(new TextDecoder().decode(scene.data),ids));
    scene.crc=crc32(scene.data);
    return writeZip(entries);
  }

  return {plan,stateFor,pictureState,boundsOf,unclippedSource};
})();
