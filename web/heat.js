import { $,api,esc,on,toast } from "./ui.js";
import { remoteBrowser } from "./remote.js";

const release=token=>api("heat",{action:"close",token}).catch(()=>{});
const options=(list,current)=>list.map((s,i)=>'<option value="'+i+'" '+(i===current?'selected':'')+'>'+esc(s)+'</option>').join("");
function ranges(stats){
  const [lo,p2,p98,hi]=stats;
  return [[0,1],[lo,hi>lo?hi:lo+1],[p2,p98>p2?p98:p2+1]];
}
export function heatPanel(p){
  const t=p.heat;
  return `<div class="block heatPanel"><h3>数值热图</h3>
  <div class="row"><button id="heatLocal" class="line grow">本地导入</button><button id="heatSSH" class="line grow">SSH 导入</button></div>
  <p class="muted">NPY、NPZ、H5 / HDF5、CSV、JSON、PKL / PICKLE、PT / PTH、单通道 PNG / TIF / TIFF。仅打开可信数据。</p>
  ${t?`<label><input type="checkbox" id="heatOn" ${t.show?"checked":""}><b class="cut grow">${esc(t.name)}</b><button class="line" id="heatRemove">移除</button></label>
  <label>分数<select class="wide" id="heatKey">${options(t.choices.map(a=>a.key+" · "+a.shape.join("×")),t.key)}</select></label>
  <label>通道（从 0 起）<input id="heatChannel" type="number" min="0" max="${t.choices[t.key].count-1}" value="${t.channel}"></label>
  ${t.sparse?`<label>图块边长 px<input type="number" id="heatPatch" min="0.01" value="${t.patch}"></label><small>原图坐标。文件含逐块宽高时优先使用。重叠处显示均值。${t.level?"请核对原图边长，文件层级 "+t.level:""}</small>`:
  `<details><summary>映射范围 · 原图像素</summary>${["x","y","width","height"].map((k,i)=>'<label>'+["左","上","宽","高"][i]+'<input type="number" id="heat'+k+'" value="'+t[k]+'"></label>').join("")}</details>`}
  <button class="line wide" id="heatApply">应用通道和坐标</button>
  <label>色带<select id="heatPalette">${options(t.palettes,t.palette)}</select></label>
  <div id="heatBar" style="height:9px;border-radius:5px;background:linear-gradient(90deg,${gradients[t.palettes[t.palette]]})"></div>
  <div class="row" style="justify-content:space-between"><small id="heatLo"></small><small id="heatHi"></small></div>
  <label>归一化<select id="heatNorm">${options(["固定 0–1","最小值 – 最大值","百分位 2–98%","自定义范围"],t.norm)}</select></label>
  <div id="heatCustom" ${t.norm===3?"":"hidden"}><label>下限<input id="heatMin" type="number" step="any" value="${t.custom[0]}"></label><label>上限<input id="heatMax" type="number" step="any" value="${t.custom[1]}"></label></div>
  <label>原始阈值 ≥<input id="heatThreshold" type="number" step="any" placeholder="留空显示全部" value="${t.threshold??""}"></label>
  <label><input type="checkbox" id="heatZero" ${t.hideZero?"checked":""}>隐藏零值背景</label>
  <label>透明度<input id="heatOpacity" type="range" min="0" max="100" value="${t.opacity}"><output>${t.opacity}%</output></label>
  <label>平滑 σ<input id="heatSmooth" type="range" min="0" max="12" step=".5" value="${t.smooth}"><output>${t.smooth}</output></label>
  <p class="muted" id="heatNote">${esc(t.note)}</p><small>${t.sampled?"统计范围由抽样估计。":""}阈值按原始分数过滤，平滑仅影响显示。悬停查看原值。</small>`:""}</div>`;
}
const gradients={
 Jet:"#000080,#0000ff,#0080ff,#00ffff,#80ff80,#ffff00,#ff8000,#ff0000,#800000",Turbo:"#30123b,#466be3,#28bceb,#32f298,#a4fc3c,#edd039,#fb8022,#d12f05,#7a0403",
 Viridis:"#440154,#3b528b,#21918c,#5ec962,#fde725",Plasma:"#0d0887,#7e03a8,#cc4778,#f89540,#f0f921",
 Inferno:"#000004,#57106e,#bc3754,#f98e09,#fcffa4",Hot:"black,red,yellow,white",Coolwarm:"#3b4cc0,#8db0fe,#ddd,#f4987a,#b40426"
};
class Overlay{
  constructor(p,info){
    Object.assign(this,info,{p,key:0,channel:0,palette:0,opacity:45,smooth:0,threshold:null,show:true,note:"",serial:0,cursor:0});
    this.patch ||= 256;
    this.note="正在读取当前视野…";
    this.defaults();
  }
  defaults(){
    const [h,w]=this.choices[this.key].shape;
    this.width ||= this.step*w || this.p.meta.width;
    this.height ||= this.step*h || this.p.meta.height;
  }
  async configure(){
    const meta=this.p.meta;
    const result=await api("heat",{action:"configure",token:this.token,key:this.choices[this.key].key,channel:this.channel,
      W:meta.width,H:meta.height,x:this.x,y:this.y,width:this.width,height:this.height,patch:this.patch});
    Object.assign(this,result);
    this.norm=this.stats[0]>=0 && this.stats[3]<=1?0:1;
    this.hideZero=this.stats[0]===0 && this.stats[3]>0 && this.stats[3]<=1;
    this.custom=ranges(this.stats)[1];
    this.image?.close();
    this.image=null;
    this.invalidate();
  }
  get range(){return this.norm===3?this.custom:ranges(this.stats)[this.norm];}
  invalidate(){this.serial++;this.last="";this.p.redraw();}
  status(msg){
    this.note=msg+(this.skipped?" · 已跳过 "+this.skipped+" 个越界块":"");
    if(this.p.app.active===this.p && $("#heatNote"))$("#heatNote").textContent=this.note;
  }
  draw(ctx,f,ox,oy,w,h){
    if(!this.show || !this.version || !f || !w || !h)return;
    if(this.image){
      const [x,y,a,b]=this.rect;
      ctx.save();
      ctx.globalAlpha=1-this.opacity/100;
      ctx.imageSmoothingEnabled=!!this.smooth;
      ctx.drawImage(this.image,ox+x*f,oy+y*f,a*f,b*f);
      ctx.restore();
    }
    const [l,t,a,b]=this.bounds;
    const x=Math.max(0,l,-ox/f),y=Math.max(0,t,-oy/f);
    const width=Math.min(this.p.meta.width,l+a,(w-ox)/f)-x,height=Math.min(this.p.meta.height,t+b,(h-oy)/f)-y;
    if(width<=0||height<=0)return;
    const rect=[x,y,width,height],size=[width,height].map(d=>Math.max(1,Math.min(1280,Math.ceil(d*f))));
    const id=JSON.stringify([rect,size]);
    if(this.last===id)return;
    this.leave();
    this.last=id;
    const serial=++this.serial;
    clearTimeout(this.timer);
    this.status("正在读取当前视野…");
    this.timer=setTimeout(async()=>{
      if(this.busy){this.last="";return;}
      this.busy=true;
      try{
        const blob=await api("heat",{action:"render",token:this.token,version:this.version,rect,size,
          range:this.range,hideZero:this.hideZero,threshold:this.threshold,smooth:this.smooth,palette:this.palettes[this.palette]},true);
        const image=await createImageBitmap(blob);
        if(serial!==this.serial){image.close();return;}
        this.image?.close();
        this.image=image;
        this.rect=rect;
        this.status("当前视野已加载 · "+image.width+" × "+image.height+" 采样");
      }catch(e){if(serial===this.serial){this.image?.close();this.image=null;this.status(e.message);toast(e.message);}}
      finally{this.busy=false;if(!this.disposed)this.p.redraw();}
    },110);
  }
  leave(){
    this.cursor++;
    clearTimeout(this.wait);
    this.tip?.remove();
  }
  hover(x,y){
    this.leave();
    if(!this.show||!this.version)return;
    const cursor=this.cursor;
    this.wait=setTimeout(async()=>{
      try{
        const r=await api("heat",{action:"point",point:[x,y],token:this.token,version:this.version});
        if(cursor!==this.cursor)return;
        this.tip ||= document.createElement("div");
        this.tip.className="heatTip";
        this.tip.textContent=r.scores.length?"原始分数 "+r.scores.join(" · ")+(r.count>12?" … 共 "+r.count+" 块":""):"无分数";
        this.p.root.append(this.tip);
      }catch(e){if(cursor===this.cursor)this.status(e.message);}
    },100);
  }
  dispose(){
    this.disposed=true;
    this.serial++;
    this.leave();
    clearTimeout(this.timer);
    this.image?.close();
    release(this.token);
  }
}

export async function attachHeat(p,info,direct=false){
    if(!info)return;
    if(!p){release(info.token);throw Error("请先打开对应的玻片，再选择数值热图。");}
    if(direct && !confirm("将 "+info.name+" 作为热图叠加到当前玻片 "+p.meta.name+"？\n如果原片不匹配，请取消后先打开对应的玻片。")){
      release(info.token);return;
    }
    const t=new Overlay(p,info);
    try{
      if(t.sparse&&!info.patch&&!info.width){
        const side=prompt("未记录图块尺寸。请输入原图上的图块边长（像素）","256");
        if(!side){t.dispose();return;}
        t.patch=+side;
      }
      await t.configure();
      if(!p.root.isConnected){t.dispose();return;}
      p.heat?.dispose();
      for(const l of p.results.layers)if(l.map)l.show=false;
      p.heat=t;
      if(p.app.active===p){p.app.tab="layers";p.app.refresh();}
      p.redraw();
    }catch(e){t.dispose();throw e;}
}
export function bindHeat(p){
  const refresh=()=>{p.redraw();if(p.app.active===p && p.app.tab==="layers")p.results.panel(p);};
  const attach=info=>attachHeat(p,info);
  on("heatLegacy",async()=>{
    const layer=p.results.layers.find(l=>l.map&&l.show);
    if(!layer)throw Error("请先勾选一个热图图层");
    const map=p.results.raw.heatmap_info[layer.title];
    if(Array.isArray(map[0]?.[0]))throw Error("彩色图缺少原始分数");
    const result={properties:{heatmap_info:{x:layer.x,y:layer.y,width:layer.tiled?layer.step*layer.map.width:layer.width,
      height:layer.tiled?layer.step*layer.map.height:layer.height,downsample:layer.step}},heatmap_info:{[layer.title]:map}};
    await attach(await api("heat",{action:"inline",result}));
  });
  on("heatLocal",async()=>{
    const button=$("#heatLocal");
    button.disabled=true;
    button.textContent="正在导入…";
    try{await attach(await api("heat",{action:"open"}));}
    finally{button.disabled=false;button.textContent="本地导入";}
  });
  on("heatSSH",()=>remoteBrowser(p.app,"heat",attach));
  const t=p.heat;
  if(!t)return;
  $("#heatZero").onchange=e=>{t.hideZero=e.target.checked;t.invalidate();};
  $("#heatOn").onchange=e=>{
    t.show=e.target.checked;
    if(t.show)for(const l of p.results.layers)if(l.map)l.show=false;
    t.leave();refresh();
  };
  on("heatRemove",()=>{t.dispose();p.heat=null;refresh();});
  $("#heatKey").onchange=e=>{
    $("#heatChannel").max=t.choices[+e.target.value].count-1;
    $("#heatChannel").value=0;
  };
  on("heatApply",async()=>{
    const before={key:t.key,channel:t.channel,x:t.x,y:t.y,width:t.width,height:t.height,patch:t.patch};
    t.key=+$("#heatKey").value;
    t.channel=+$("#heatChannel").value;
    for(const k of t.sparse?["patch"]:["x","y","width","height"])t[k]=+$("#heat"+(k==="patch"?"Patch":k)).value;
    t.leave();
    try{await t.configure();}catch(e){Object.assign(t,before);throw e;}
    refresh();
  });
  function legend(){
    $("#heatLo").textContent=Number(t.range[0].toPrecision(5));
    $("#heatHi").textContent=Number(t.range[1].toPrecision(5));
    $("#heatBar").style.background="linear-gradient(90deg,"+gradients[t.palettes[t.palette]]+")";
  }
  legend();
  for(const key of ["Palette","Opacity","Smooth","Norm","Threshold","Min","Max"]){
    $("#heat"+key).oninput=e=>{
      const el=e.target;
      if(!el.validity.valid)return;
      if(key==="Min"||key==="Max")t.custom[key==="Min"?0:1]=+el.value;
      else t[key.toLowerCase()]=el.value===""?null:+el.value;
      if(el.type==="range")el.nextElementSibling.textContent=el.value+(key==="Opacity"?"%":"");
      $("#heatCustom").hidden=t.norm!==3;
      legend();
      if(key==="Opacity")p.redraw();
      else if(t.range[0]<t.range[1])t.invalidate();
      else t.status("上限须大于下限");
    };
  }
}
