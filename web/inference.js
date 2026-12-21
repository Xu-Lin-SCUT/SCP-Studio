import { $, api, close, modal, on, toast } from "./ui.js";

export function bounds(p,scope) {
  const {width,height}=p.meta;
  if(scope==="full")return [0,0,width,height];
  let l,t,r,b;
  if(scope==="mark"){
    const pts=p.rec.selected.location;
    l=t=Infinity; r=b=-Infinity;
    for(const [x,y] of pts){
      l=Math.min(l,x);r=Math.max(r,x);t=Math.min(t,y);b=Math.max(b,y);
    }
  }else{
    const [cx,cy]=p.center();
    const w=scope==="center"?512:p.root.clientWidth/p.factor();
    const h=scope==="center"?512:p.root.clientHeight/p.factor();
    l=cx-w/2;t=cy-h/2;r=cx+w/2;b=cy+h/2;
    if(scope==="center"){
      l=Math.round(l);t=Math.round(t);r=l+w;b=t+h;
    }
  }
  const x=Math.max(0,Math.floor(l)),y=Math.max(0,Math.floor(t));
  return [x,y,Math.min(width,Math.ceil(r))-x,Math.min(height,Math.ceil(b))-y];
}

export async function inferenceDialog(p,apply) {
  if(!p.ready)return toast("请等待图像加载完成");
  const installed=await api("models",{});
  if(p.app.active!==p)return;
  if(!installed.some(k=>!p.meta.channels || k!=="versatile_he"))return toast("未安装可用于此图像的模型，内置 HE 模型仅适合明场图像");
  const m=p.meta,small=Math.max(m.width,m.height)<=1024;
  const mark=p.rec.selected,selected=mark && ["固定矩形","矩形","多边形"].includes(mark.tool);
  modal("细胞核分割",`
    <label>预训练模型<select id="net" class="wide">
      ${m.channels?"":'<option value="versatile_he">StarDist · HE 明场</option>'}
      <option value="versatile_fluo">StarDist · 荧光核</option>
      <option value="paper_dsb2018">StarDist · DSB 2018 荧光核</option>
    </select></label>
    ${m.channels?'<label>核染通道<select id="netPlane">'+Array.from({length:m.channels},(_,i)=>'<option value="'+i+'">通道 '+(i+1)+'</option>').join("")+'</select></label>':""}
    <p id="netHelp" class="muted"></p>
    <label>推理范围<select class="wide" id="netScope">
      ${small?'<option value="full">整张图片</option>':""}
      <option value="center">视野中心 512 × 512 像素</option>
      <option value="view">当前可见区域</option>
      ${selected?'<option value="mark">选中标注内的核（按中心点）</option>':""}
    </select></label>
    <label class="field">检出阈值<input id="netThreshold" type="number" min="0.2" max="0.99" step="0.001" required></label>
    <small>调低阈值通常能检出更多核，也可能增加误检。仅供科研复核，不区分细胞类别。</small>
    <p id="netRegion"></p>
    <p role="status" id="netStatus">本机 CPU 运行，按原图像素读取。关闭窗口会丢弃本次结果。请在换图前导出需要保留的预测。</p>
    <button id="runNet" class="primary wide">开始分割</button>`);
  const model=$("#net"),scope=$("#netScope"),threshold=$("#netThreshold"),run=$("#runNet"),status=$("#netStatus");
  for(const opt of [...model.options])if(!installed.includes(opt.value))opt.remove();
  if(selected)scope.value="mark";
  function selectModel(){
    threshold.value=({versatile_he:.692,versatile_fluo:.479,paper_dsb2018:.418})[model.value];
    $("#netHelp").textContent=model.value==="versatile_he"?"适合 HE 染色的 RGB 图像。不要用于 IHC 评分。":
      m.channels?"请选择亮核、暗背景的核染通道。":"适合暗背景、亮核图像，按 RGB 最大值提取亮度。";
  }
  function selectRegion(){
    const [x,y,w,h]=bounds(p,scope.value);
    run.disabled=Math.min(w,h)<16 || Math.max(w,h)>1024;
    $("#netRegion").textContent=run.disabled?"范围需在 16 至 1024 原图像素之间，请缩小选区、放大视野或选择中心图块。":
      "左上角 ("+x+", "+y+") · "+w+" × "+h+" px";
  }
  model.onchange=selectModel;
  scope.onchange=selectRegion;
  selectModel();selectRegion();
  on("runNet",async()=>{
    if(!threshold.reportValidity())return;
    const query={id:m.id,model:model.value,threshold:threshold.valueAsNumber,
      channel:Number($("#netPlane")?.value||0),rect:bounds(p,scope.value)};
    if(scope.value==="mark" && mark.tool==="多边形")query.roi={location:mark.location,holes:mark.holes};
    if(!p.results.dirty && p.results.raw.nucleus_info && !confirm("成功后将替换当前细胞核图层。需要保留的结果请先导出。继续吗？"))return;
    const controls=[model,scope,threshold,run,$("#netPlane")].filter(Boolean);
    controls.forEach(el=>el.disabled=true);
    status.textContent="正在读取图块并在本机分割…";
    const active=()=>status.isConnected && $("dialog").open && p.app.active===p;
    try{
      const result=await api("predict",query);
      if(!active())return;
      if(!result.nucleus_info.type.length){
        status.textContent="未检出细胞核。请核对染色、图像尺度和阈值。原有结果已保留。";return;
      }
      apply(result);
      close();
      toast(result.status);
    }catch(e){if(active())status.textContent=e.message;}
    finally{controls.forEach(el=>el.disabled=false);}
  });
}

export async function heatDialog(p,apply){
  const {id,width,height}=p.meta;
  const call=(action,params={})=>api("heatjob",{id,action,...params});
  const cfg=await call("settings");
  let last=await call("last");
  if(!last.key)last=null;
  if(p.app.active!==p)return;
  const marked=["固定矩形","矩形","多边形"].includes(p.rec.selected?.tool);
  modal("Slurm · 核热图",`
    <details id="heatPaths"><summary>服务器目录</summary>
      <label>模型部署根目录<input class="wide" id="heatRoot"></label>
      <label>结果目录<input class="wide" id="heatOutput" placeholder="默认存到部署目录下的 heatmap/jobs"></label>
      <small>填写绝对路径或 ~/ 开头的目录。只使用可信的部署目录，提交时将执行其中的作业脚本。</small>
    </details>
    <div class="row"><select id="heatModel" aria-label="服务器模型" class="grow"></select><button id="heatReload" class="line">刷新模型</button></div>
    <small id="heatNote" role="status"></small>
    ${p.meta.channels?'<label>荧光核染通道<select id="heatCh">'+Array.from({length:p.meta.channels},(_,i)=>'<option value="'+i+'">'+(i+1)+'</option>').join('')+'</select></label>':''}
    <label>分析区域<select id="heatScope" class="wide">
      <option value="center">视野中心 512 × 512</option>
      <option value="view">当前视野</option>
      ${marked?'<option value="mark">选中标注的外接矩形</option>':''}
      <option value="full">整张图像</option><option value="custom">自定义原图坐标</option>
    </select></label>
    <div class="row">${["左 X","上 Y","宽","高"].map((s,i)=>'<label>'+s+'<input class="wide" style="min-width:0;width:100%" type="number" id="heatDim'+i+'" min="'+(i<2?0:16)+'" required></label>').join("")}</div>
    <label>推理分辨率<select class="wide" id="heatScale"><option value="0">自动 · 优先原图</option>
      ${Array.from({length:Math.max(1,Math.floor(Math.log2(Math.max(width,height)/16))+1)},(_,i)=>'<option value="'+2**i+'">'+(i?'降采样 '+2**i+' 倍':'原图')+'</option>').join("")}</select></label>
    <p id="heatSize"></p>
    <small>选区传回当前 SSH 服务器。申请 2 核、2 GB、最长 5 分钟。红色为高核中心得分，不代表肿瘤概率。</small>
    <button id="submitHeat" class="primary wide">提交作业</button>
    <p id="heatState" style="overflow-wrap:anywhere" role="status"></p>
    <button id="checkHeat" class="line wide">查询上次作业并加载热图</button>
    <small>关闭窗口后可稍后查询。加载会替换当前热图。</small>`);
  const status=$("#heatState"),submit=$("#submitHeat"),check=$("#checkHeat");
  const active=()=>status.isConnected && $("dialog").open && p.app.active===p;
  const label=()=>last?"作业 "+last.job+" · "+(last.model||"HE")+" · "+last.rect.join(", ")+" (x, y, 宽, 高)":"尚未提交作业";
  const root=$("#heatRoot"),output=$("#heatOutput"),model=$("#heatModel"),note=$("#heatNote"),scope=$("#heatScope"),level=$("#heatScale");
  const fields=[0,1,2,3].map(i=>$("#heatDim"+i));
  let rect,scale,locked=false,request=0;
  root.value=cfg.root||"~/SCP-Models";
  output.value=cfg.output||"";
  function update(){
    rect=fields.map(f=>f.valueAsNumber);
    const [x,y,w,h]=rect;
    scale=+level.value||1;
    if(!+level.value)while(Math.max(w,h)>2048*scale)scale*=2;
    const a=Math.ceil(w/scale),b=Math.ceil(h/scale);
    const ok=fields.every(f=>f.validity.valid)&&x+w<=width&&y+h<=height&&Math.min(a,b)>=16&&Math.max(a,b)<=2048;
    $("#heatSize").textContent=ok?"输入 "+a+" × "+b+" px · "+(scale===1?"原图":"降采样 "+scale+" 倍，细胞核细节可能丢失"):"请检查边界和分辨率，推理输入每边须在 16 至 2048 像素之间";
    submit.disabled=locked||!ok||!model.value;
    check.disabled=locked||!last;
  }
  function preset(){
    if(scope.value!=="custom")bounds(p,scope.value).forEach((v,i)=>fields[i].value=v);
    update();
  }
  const busy=v=>{locked=v;update();};
  scope.value=marked?"mark":Math.max(width,height)<=512?"full":"center";
  scope.onchange=preset;
  fields.forEach(f=>f.oninput=()=>{scope.value="custom";update();});
  level.onchange=update;
  status.textContent=label();
  preset();
  root.oninput=()=>{request++;model.replaceChildren();note.textContent="请刷新模型";update();};
  async function refresh(){
    const ticket=++request;
    model.replaceChildren();
    note.textContent="正在读取服务器模型清单…";
    update();
    try{
      const list=await call("models",{root:root.value.trim()});
      if(ticket!==request||!active())return;
      for(const [key,item] of Object.entries(list)){
        if(!p.meta.channels||item.channels===1)model.add(new Option(item.title,key));
      }
      if([...model.options].some(o=>o.value===cfg.model))model.value=cfg.model;
      note.textContent=model.value?"明场请选择 HE，暗背景亮核请选择荧光。":"没有匹配模型";
    }catch(e){if(ticket===request&&active()){$("#heatPaths").open=true;note.textContent=e.message;}}
    update();
  }
  $("#heatReload").onclick=refresh;
  refresh();
  async function query(){
    if(!active())return;
    busy(true);
    status.textContent=label()+" · 正在查询…";
    try{
      const res=await api("heatjob",{id,action:"status",key:last.key});
      if(!active())return;
      if(res.result){
        const a=res.result.properties.heatmap_info;
        if([a.x,a.y,a.width,a.height].some((v,i)=>v!==last.rect[i]))throw Error("作业坐标与切片不一致");
        apply(res.result);
        close();
        toast("作业 "+last.job+" 已加载 · 红色表示核中心得分高");
        return;
      }
      const state=({PENDING:"排队中",RUNNING:"计算中",CONFIGURING:"准备中",COMPLETING:"写入结果",FAILED:"失败",TIMEOUT:"超时",CANCELLED:"已取消"})[res.state]||res.state;
      status.textContent=label()+" · "+state+" · "+(last.output||"heatmap/jobs")+"/"+last.key+"/job.log";
      if(["PENDING","RUNNING","CONFIGURING","COMPLETING"].includes(res.state)){
        setTimeout(query,15000);
        return;
      }
    }catch(e){status.textContent=label()+" · "+e.message;}
    busy(false);
  }
  check.onclick=query;
  submit.onclick=async()=>{
    if(last&&!confirm("再次提交会更新本机上次作业记录，服务器仍保留旧结果。继续吗？"))return;
    busy(true);
    status.textContent="正在提交，请勿重复操作…";
    try{
      const job=await call("submit",{rect,scale,model:model.value,channel:Number($("#heatCh")?.value||0),root:root.value.trim(),output:output.value.trim()});
      last=job;
      if(!active())return;
      status.textContent=label()+" · 已提交";
      setTimeout(query,4000);
    }catch(e){status.textContent=e.message;busy(false);}
  };
}
