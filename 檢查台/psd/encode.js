"use strict";

// Runs inside a worker started by PsdEncoder. It must not refer to anything outside
// itself, because a file: page can only start a worker from this function's source.
//
// Layers arrive from the bottom of the stack upwards, which is also PSD order. The
// output is 8-bit RGB with an sRGB profile, one pixel layer per part, unique names,
// and no masks or effects: the form Live2D Cubism asks for.
function psdWorker(){
  let doc=null;

  class Writer{
    constructor(){this.chunks=[];this.length=0;}
    raw(bytes){this.chunks.push(bytes);this.length+=bytes.byteLength;return this;}
    text(value){return this.raw(Uint8Array.from(value,c=>c.charCodeAt(0)));}
    u8(...values){return this.raw(Uint8Array.from(values));}
    u16(value){return this.u8(value>>>8&255,value&255);}
    u32(value){return this.u8(value>>>24&255,value>>>16&255,value>>>8&255,value&255);}
    zero(count){return count>0?this.raw(new Uint8Array(count)):this;}
    pad(multiple){return this.zero((multiple-this.length%multiple)%multiple);}
    add(writer){this.chunks.push(...writer.chunks);this.length+=writer.length;return this;}
    // A length field followed by its block.
    block(writer){return this.u32(writer.length).add(writer);}
    bytes(){
      const out=new Uint8Array(this.length);let at=0;
      for(const chunk of this.chunks){out.set(chunk,at);at+=chunk.byteLength;}
      return out;
    }
  }
  const unicode=(out,value)=>{
    out.u32(value.length);
    for(let i=0;i<value.length;i++)out.u16(value.charCodeAt(i));
    return out;
  };

  // A matrix profile with the sRGB primaries (adapted to D50) and its transfer curve.
  function srgbProfile(){
    const fixed=v=>Math.round(v*65536);
    const xyz=(x,y,z)=>new Writer().text("XYZ ").zero(4).u32(fixed(x)).u32(fixed(y)).u32(fixed(z)).bytes();
    const name="sRGB",curve=new Writer().text("curv").zero(4).u32(1024);
    for(let i=0;i<1024;i++){
      const v=i/1023;
      curve.u16(Math.round(65535*(v<=.04045?v/12.92:((v+.055)/1.055)**2.4)));
    }
    const trc=curve.bytes();
    const tags=[
      ["desc",new Writer().text("desc").zero(4).u32(name.length+1).text(name+"\0").zero(78).pad(4).bytes()],
      ["cprt",new Writer().text("text").zero(4).text("Public domain\0").pad(4).bytes()],
      ["wtpt",xyz(.9642,1,.8249)],["rXYZ",xyz(.43607,.22249,.01392)],
      ["gXYZ",xyz(.38515,.71687,.09708)],["bXYZ",xyz(.14307,.06061,.7141)],
      ["rTRC",trc],["gTRC",trc],["bTRC",trc]
    ];
    const start=128+4+12*tags.length,data=new Writer(),table=new Writer().u32(tags.length),seen=new Map();
    for(const [tag,bytes] of tags){
      if(!seen.has(bytes)){seen.set(bytes,start+data.length);data.raw(bytes).pad(4);}
      table.text(tag).u32(seen.get(bytes)).u32(bytes.length);
    }
    const head=new Writer().u32(start+data.length).zero(4).u32(0x02100000).text("mntrRGB XYZ ")
      .u16(2026).u16(1).u16(1).zero(6).text("acsp").zero(28).u32(0xf6d6).u32(0x10000).u32(0xd32d).zero(48);
    return head.add(table).add(data).bytes();
  }

  // PackBits, one row at a time. Returns the number of bytes written.
  function packRow(source,start,step,count,out,at){
    const first=at;let i=0;
    while(i<count){
      const value=source[start+i*step];let run=1;
      while(run<128&&i+run<count&&source[start+(i+run)*step]===value)run++;
      if(run>2||(run===2&&i+run===count)){out[at++]=257-run&255;out[at++]=value;i+=run;continue;}
      const head=at++;let n=0;
      while(n<128&&i<count){
        const v=source[start+i*step];
        if(i+2<count&&source[start+(i+1)*step]===v&&source[start+(i+2)*step]===v)break;
        out[at++]=v;i++;n++;
      }
      out[head]=n-1;
    }
    return at-first;
  }
  function packChannel(pixels,width,height,channel){
    const counts=new Uint8Array(height*2);
    const out=new Uint8Array(height*(width+(width>>7)+2));let at=0;
    for(let y=0;y<height;y++){
      const size=packRow(pixels,y*width*4+channel,4,width,out,at);
      counts[2*y]=size>>>8;counts[2*y+1]=size&255;at+=size;
    }
    return {counts,data:out.slice(0,at)};
  }

  const surface=(width,height,read=false)=>
    new OffscreenCanvas(width,height).getContext("2d",{willReadFrequently:read});

  function begin({width,height}){
    doc={width,height,layers:[],picture:surface(width,height,true),run:null,runVisible:true};
  }
  // A clipped run is built on its own surface, then laid over the picture.
  function settle(){
    if(doc.run&&doc.runVisible)doc.picture.drawImage(doc.run.canvas,0,0);
    if(doc.run)doc.run.canvas.width=doc.run.canvas.height=1;
    doc.run=null;
  }

  function layer({bitmap,x,y,name,plain,clip,visible,shown,basis}){
    const {width,height}=bitmap;
    const view=surface(width,height,true);
    view.drawImage(bitmap,0,0);
    if(!clip){
      settle();
      if(shown&&!basis)doc.picture.drawImage(bitmap,x,y);
      if(basis){
        doc.run=surface(doc.width,doc.height,true);doc.runVisible=shown;
        doc.run.drawImage(bitmap,x,y);
      }
    }else if(shown&&doc.run){
      doc.run.globalCompositeOperation="source-atop";
      doc.run.drawImage(bitmap,x,y);
    }
    bitmap.close();
    const {data}=view.getImageData(0,0,width,height);
    let left=width,right=-1,top=height,bottom=-1;
    for(let row=0,i=3;row<height;row++)for(let column=0;column<width;column++,i+=4){
      if(!data[i])continue;
      if(column<left)left=column;
      if(column>right)right=column;
      if(row<top)top=row;
      bottom=row;
    }
    if(right<0)return {empty:true};
    const w=right-left+1,h=bottom-top+1;
    const pixels=w===width&&h===height?data:view.getImageData(left,top,w,h).data;
    doc.layers.push({name,plain,clip,visible,box:[y+top,x+left,y+bottom+1,x+right+1],
      channels:[3,0,1,2].map(channel=>packChannel(pixels,w,h,channel))});
    return {box:[x+left,y+top,w,h]};
  }
  // type 3 closes a folder at its bottom. Type 1 is the folder itself, on top.
  function folder({name,plain,visible,type}){doc.layers.push({name,plain,visible,folder:type});}

  function record(out,entry,id){
    for(const value of entry.box??[0,0,0,0])out.u32(value);
    out.u16(4);
    [0xffff,0,1,2].forEach((channel,i)=>{
      const data=entry.channels?.[i];
      out.u16(channel).u32(data?2+data.counts.length+data.data.length:2);
    });
    const pass=entry.folder===1||entry.folder===2;
    out.text("8BIM").text(pass?"pass":"norm").u8(255,entry.clip?1:0,8|(entry.visible?0:2)|(entry.folder?16:0),0);
    const extra=new Writer().u32(0).u32(0);
    const plain=entry.plain.replace(/[^\x20-\x7e]/g,"").slice(0,250)||"Layer "+id;
    extra.u8(plain.length).text(plain).pad(4);
    const tag=(key,data)=>extra.text("8BIM").text(key).block(data.pad(4));
    tag("luni",unicode(new Writer(),entry.name));
    tag("lyid",new Writer().u32(id));
    if(entry.folder){
      const kind=new Writer().u32(entry.folder);
      if(pass)kind.text("8BIMpass");
      tag("lsct",kind);
    }
    out.block(extra);
  }

  // The flattened picture, matted on white as Photoshop stores it, and how far it is
  // from the drawing Studio shows.
  function flatten(reference){
    const {width,height,picture}=doc,rows=[[],[],[],[]],counts=[0,1,2,3].map(()=>new Uint8Array(height*2));
    const other=surface(width,height,true);
    other.drawImage(reference,0,0);reference.close();
    let painted=0,different=0,worst=0,total=0;
    const strip=256,scratch=new Uint8Array(width+(width>>7)+2);
    for(let y=0;y<height;y+=strip){
      const h=Math.min(strip,height-y);
      const a=picture.getImageData(0,y,width,h).data,b=other.getImageData(0,y,width,h).data;
      for(let i=0;i<a.length;i+=4){
        const p=a[i+3],q=b[i+3];
        if(!p&&!q){a[i]=a[i+1]=a[i+2]=255;continue;}
        painted++;
        let gap=Math.abs(p-q);
        for(let k=i;k<i+3;k++){
          gap=Math.max(gap,Math.abs(a[k]*p-b[k]*q)/255);
          a[k]=Math.round((a[k]*p+255*(255-p))/255);
        }
        total+=gap;
        if(gap>worst)worst=gap;
        if(gap>8)different++;
      }
      for(let channel=0;channel<4;channel++)for(let row=0;row<h;row++){
        const size=packRow(a,row*width*4+channel,4,width,scratch,0);
        counts[channel][2*(y+row)]=size>>>8;counts[channel][2*(y+row)+1]=size&255;
        rows[channel].push(scratch.slice(0,size));
      }
    }
    return {rows,counts,check:{painted,different,worst:Math.round(worst),mean:painted?total/painted:0}};
  }

  function finish({reference}){
    settle();
    const {width,height,layers}=doc,merged=flatten(reference);
    const resource=(id,data)=>new Writer().text("8BIM").u16(id).u16(0).block(data).pad(2);
    const resources=new Writer()
      .add(resource(1005,new Writer().u32(72<<16).u16(1).u16(1).u32(72<<16).u16(1).u16(1)))
      .add(resource(1039,new Writer().raw(srgbProfile())))
      .add(resource(1057,unicode(unicode(new Writer().u32(1).u8(1),"Nibelle Studio"),"Nibelle Studio").u32(1)));

    const info=new Writer();
    // A negative count marks the first extra channel as the picture's transparency.
    info.u16(-layers.length&0xffff);
    layers.forEach((entry,i)=>record(info,entry,i+1));
    const file=new Writer().text("8BPS").u16(1).zero(6).u16(4).u32(height).u32(width).u16(8).u16(3);
    file.u32(0).block(resources);
    for(const entry of layers){
      for(let i=0;i<4;i++){
        const data=entry.channels?.[i];
        info.u16(data?1:0);
        if(data)info.raw(data.counts).raw(data.data);
      }
    }
    info.pad(4);
    file.u32(info.length+8).block(info).u32(0);
    file.u16(1);
    for(const row of merged.counts)file.raw(row);
    const size=file.length+merged.rows.reduce((sum,list)=>sum+list.reduce((n,row)=>n+row.length,0),0);
    const blob=new Blob([...file.chunks,...merged.rows.flat()],{type:"image/vnd.adobe.photoshop"});
    if(size>=2**31)throw Error("PSD 超出 2 GB，請降低尺寸後重試");
    doc=null;
    return {blob,check:merged.check};
  }

  const actions={begin,layer,folder,finish};
  self.onmessage=({data:{id,op,args}})=>{
    try{self.postMessage({id,value:actions[op](args)});}
    catch(error){self.postMessage({id,error:error?.message||String(error)});}
  };
}

class PsdEncoder{
  constructor(){
    const url=URL.createObjectURL(new Blob(["("+psdWorker+")()"],{type:"text/javascript"}));
    this.worker=new Worker(url,{name:"Nibelle PSD"});
    URL.revokeObjectURL(url);
    this.jobs=new Map();this.serial=0;
    this.worker.onmessage=({data})=>{
      const job=this.jobs.get(data.id);
      this.jobs.delete(data.id);
      if(data.error)job?.reject(Error(data.error));else job?.resolve(data.value);
    };
    this.worker.onerror=event=>{event.preventDefault();this.close(Error(event.message||"PSD 編碼執行緒意外退出"));};
  }
  send(op,args,transfer=[]){
    if(this.closed)return Promise.reject(this.closed);
    return new Promise((resolve,reject)=>{
      const id=++this.serial;
      this.jobs.set(id,{resolve,reject});
      this.worker.postMessage({id,op,args},transfer);
    });
  }
  close(error=new DOMException("匯出已取消","AbortError")){
    if(this.closed)return;
    this.closed=error;
    this.worker.terminate();
    for(const job of this.jobs.values())job.reject(error);
    this.jobs.clear();
  }
}
