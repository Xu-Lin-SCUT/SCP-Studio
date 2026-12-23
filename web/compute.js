import {$,api,close,modal,toast} from "./ui.js";
import {bounds} from "./inference.js";

export async function computeDialog(initial,p,apply,back){
  const id=p?.meta.id, marked=["矩形","固定矩形","多边形"].includes(p?.rec.selected?.tool);
  const field=(name,label,value="",type="text")=>`<label style="min-width:0;flex:1">${label}<input class="wide" id="cp${name}" type="${type}" value="${value}"></label>`;
  const number=(key,label,value)=>field(key,label,value,"number");
  modal(p?"服务器推理":"计算服务器",`
    <label>SSH 服务器<input class="wide" id="cpHost" list="cpHosts" ${p?"readonly":""}></label>
    <datalist id="cpHosts"></datalist>
    <details id="cpConfig" ${p?"":"open"}><summary>部署目录与 Python 环境</summary>
      ${field("root","个人工作目录")}${field("output","作业目录（留空使用工作目录下的 jobs）")}
      ${field("python","计算节点 Python（留空使用独立 venv）")}<datalist id="cpEnvs"></datalist>
      ${field("runtime","额外依赖目录（可选）")}
      <div class="row"><button id="cpDeploy" class="line">一键部署</button>
      <button id="cpInstall" class="line">安装 CPU 环境</button>
      ${p?"":'<button id="cpForget">移除配置</button>'}</div>
      <small>仅使用可信目录。部署更新工作目录下的 agent 和 builtin，保留自定义插件。普通 Linux 可独立安装基础依赖，PyTorch 选已有环境。</small>
    </details>
    <div class="row"><button class="line" id="cpProbe">检测并保存</button>${p?"":'<button id="cpUse" class="primary">切换到此服务器</button>'}</div>
    <p id="cpInfo" role="status" style="overflow-wrap:anywhere"></p>
    <div id="cpSubmitBox" hidden>
      <label>模型<select class="wide" id="cpModel"></select></label>
      <label id="cpClassBox">输出类别<select class="wide" id="cpClass"></select></label>
      <label>分析范围<select class="wide" id="cpScope"><option value="full">整张 WSI</option><option value="view">当前视野</option>
      ${marked?'<option value="mark">选中标注外接框</option>':""}</select></label>
      <div class="row">${number("tile","边长 px",256)}${number("stride","步长 px",256)}${number("scale","降采样倍数",1)}${number("batch","批大小",4)}</div>
      <p id="cpEstimate"></p>
      <label>运行方式<select class="wide" id="cpMode"></select></label>
      <div id="cpReuse" hidden><label>已有作业<select class="wide" id="cpParent"></select></label>
      <small>仅选自己获准使用的空闲作业。已分配不代表空闲。取消只停止本次推理，资源不足不会新建作业。</small></div>
      <details id="cpResourceBox"><summary id="cpResources">本次推理资源设置</summary>
        <label>设备<select class="wide" id="cpDevice"><option value="cpu">CPU</option><option value="cuda">CUDA · 单卡</option></select></label>
        ${field("partition","Slurm 分区（可留空）")}<datalist id="cpQueues"></datalist>
        <div class="row">${number("cpus","CPU 核",2)}${number("mem","Slurm GB",4)}${number("minutes","Slurm 分钟",10)}</div>
        <small id="cpPolicy"></small>
      </details>
      <button class="primary wide" id="cpSubmit">提交推理</button>
    </div>
    <section id="cpJobs" hidden style="display:block">
      <h3>本片作业</h3><select class="wide" id="cpHistory"></select>
      <div class="row"><button class="line" id="cpRefresh">查询并加载</button><button id="cpCancel">取消作业</button></div>
      <p id="cpStatus" role="status" style="white-space:pre-wrap;overflow-wrap:anywhere"></p>
    </section>`);
  const el=k=>$("#cp"+k), host=el("Host"),info=el("Info"),status=el("Status"),history=el("History"),box=el("SubmitBox"),jobs=el("Jobs");
  const config=["root","python","runtime","output"];
  const active=()=>info.isConnected&&$("dialog").open&&(!p||p.app.active===p);
  const ids=new Map(), labels=new Map();
  const selectedHost=()=>ids.get(host.value.trim())||host.value.trim();
  const call=(action,args={})=>api("compute",{action,host:selectedHost(),id,...args});
  const values=()=>Object.fromEntries(config.map(k=>[k,el(k).value.trim()]));
  const setConfig=cfg=>config.forEach(k=>el(k).value=cfg[k]||"");
  const choices=(node,items)=>node.replaceChildren(...items.map(v=>new Option(v,v)));
  host.disabled=true;
  jobs.style.display="none";
  el("python").setAttribute("list","cpEnvs");
  el("partition").setAttribute("list","cpQueues");
  let models={},revision=0,timer,jobList=[],allocations=[],autoDevice=false;
  const busy=b=>{for(const n of ["Probe","Deploy","Install","Submit","Forget","Use",...config])if(el(n))el(n).disabled=b;host.disabled=b;};
  async function setup(action){
    if(!host.value.trim())return info.textContent="请输入 SSH 别名或主机名";
    if(action==="deploy"&&!confirm("向此服务器的个人工作目录部署推理组件和 HE 权重？仅使用自己管理的目录。"))return;
    if(action==="install"&&!confirm("在工作目录创建 venv 并从软件源安装 CPU 依赖？需要联网。"))return;
    busy(true);
    box.hidden=true;
    info.textContent="正在连接 "+host.value+"…";
    try{
      const res=await call(action,values());
      if(!active())return;
      setConfig(res.config);
      models=res.models;
      choices(el("Envs"),res.envs);
      choices(el("Queues"),res.partitions);
      allocations=res.allocations||[];
      const modes=res.slurm?[new Option("新建 Slurm 作业","slurm")]:[new Option("普通 Linux 后台","direct")];
      if(res.slurm&&res.allocations)modes.unshift(new Option("复用已有 Slurm 作业","existing"));
      el("Mode").replaceChildren(...modes);
      el("Parent").replaceChildren(new Option(allocations.length?"请选择空闲作业":"暂无运行中作业，请重新检测",""),
        ...allocations.map(a=>new Option([a.id,a.name,a.partition,a.cpus+" 核",a.gres,"剩 "+a.left].join(" · "),a.id)));
      autoDevice=res.autoDevice===true;
      const titles=Object.values(models).map(m=>m.title);
      info.textContent=[res.slurm?"Slurm · GPU 由计算节点核验":res.cuda?"检测到 nvidia-smi":"普通 Linux",...titles].join(" · ");
      if(!res.config.python&&!res.hasVenv)info.textContent+="。请选择计算 Python 或安装独立环境。";
      if(!p||!titles.length)return;
      el("Model").replaceChildren(...Object.entries(models).map(([key,m])=>new Option(m.title,key)));
      box.hidden=false;
      selectModel();
    }catch(e){if(active()){el("Config").open=true;info.textContent=e.message+" 请检查目录，首次使用请先部署。";}}
    finally{if(active())busy(false);}
  }
  function estimate(){
    const [x,y,w,h]=bounds(p,el("Scope").value),s=+el("stride").value * +el("scale").value;
    const count=Math.ceil(w/s)*Math.ceil(h/s);
    el("Estimate").textContent=w+" × "+h+" 原图像素 · "+count.toLocaleString()+" 块，含边缘补白";
    const reuse=el("Mode").value==="existing";
    el("Reuse").hidden=!reuse;
    el("partition").parentElement.hidden=el("Mode").value!=="slurm";
    el("mem").parentElement.hidden=el("Mode").value!=="slurm";
    el("minutes").parentElement.hidden=el("Mode").value==="direct";
    el("Submit").textContent=reuse?"在已有作业内推理":el("Mode").value==="slurm"?"新建 Slurm 作业":"启动后台推理";
    const a=allocations.find(v=>v.id===el("Parent").value);
    const gpu=!!a&&/(?:^|[:,/])gpu(?=[:=,]|$)/.test(a.gres)&&models[el("Model").value]?.gpu!==false;
    const device=el("Device").value;
    const label=device==="auto"?(!a?"自动":gpu?"自动 · 优先空闲 GPU":"自动 · CPU"):device==="cuda"?"CUDA":"CPU";
    el("Resources").textContent=(reuse?"本次推理资源设置":el("Mode").value==="slurm"?"新作业资源设置":"后台推理资源设置")+" · "+label;
    el("Policy").textContent=reuse?(autoDevice?"自动模式会核验模型、运行环境和分配的设备。发现忙卡或无法确认空闲时停止。":"请更新服务器组件以启用自动设备。"):el("Mode").value==="direct"?"普通模式不强制内存和时限。":"以下资源用于申请新作业。";
    el("Submit").disabled=!Number.isFinite(count)||count<1||count>500000||(reuse&&!a)||(reuse&&device==="cuda"&&!gpu);
  }
  function resetResources(){
    const reuse=el("Mode").value==="existing";
    const m=models[el("Model").value];
    const a=allocations.find(v=>v.id===el("Parent").value);
    const canGpu=m.gpu??["torch","onnx"].includes(m.engine);
    const opts=[new Option("CPU","cpu")];
    if(canGpu&&(!reuse||!a||/(?:^|[:,/])gpu(?=[:=,]|$)/.test(a.gres)))
      opts.push(new Option(m.engine==="onnx"?"CUDA · 需 onnxruntime-gpu":"CUDA · 需 GPU 版 PyTorch","cuda"));
    if(reuse&&autoDevice)opts.unshift(new Option("自动 · 优先空闲 GPU","auto"));
    el("Device").replaceChildren(...opts);
    el("ResourceBox").open=!reuse;
    if(reuse)el("cpus").value=Math.min(2,a?.cpus||2);
    estimate();
  }
  function selectModel(){
    const m=models[el("Model").value];
    el("tile").value=el("stride").value=m.tile;
    choices(el("Class"),m.classes);
    el("ClassBox").hidden=!m.classes.length;
    resetResources();
  }
  function showJobs(list){
    jobList=list;
    jobs.style.display=list.length?"block":"none";
    jobs.hidden=!list.length;
    history.replaceChildren(...list.map(j=>new Option(j.job+" · "+j.title+" · "+j.key.slice(0,6),j.key)));
  }
  async function query(action="status"){
    clearTimeout(timer);
    const job=jobList[history.selectedIndex];
    if(!job||!active())return;
    if(action==="cancel"&&!confirm("取消本片作业 "+job.job+"？"))return;
    status.textContent="查询中…";
    try{
      const res=await call(action,{key:job.key});
      if(!active()||history.value!==job.key)return;
      if(res.state==="READY"){
        const props=res.result.properties.heatmap_info;
        apply(res.result);close();toast("已加载 "+job.title+" · "+props.tiles+" 块 · "+(props.device||"旧结果"));
        return;
      }
      const pg=res.progress;
      status.textContent=[res.state,pg?.total?pg.done+" / "+pg.total+" 块":"",job.folder,res.error,res.log].filter(Boolean).join("\n");
      if(["RUNNING","PENDING","CONFIGURING","COMPLETING","CANCELLING","COMPLETED"].includes(res.state))
        timer=setTimeout(()=>query(),15000);
    }catch(e){status.textContent=e.message;}
  }
  el("Submit").onclick=async()=>{
    const model=el("Model").value, m=models[model];
    const args={...values(),mode:el("Mode").value,model,digest:m.digest,device:el("Device").value,
      partition:el("partition").value.trim(),rect:bounds(p,el("Scope").value),classIndex:Math.max(0,el("Class").selectedIndex)};
    for(const k of ["tile","stride","scale","batch","cpus","minutes","mem"])args[k]=el(k).valueAsNumber;
    if(args.mode==="existing"){
      const selected=allocations.find(a=>a.id===el("Parent").value);
      if(!selected)return;
      args.parent=selected.id;
      args.started=selected.start;
    }
    if(!confirm(host.value+" · "+m.title+" · "+el("Mode").selectedOptions[0].text+" "+(args.parent||"")+" · "+args.device+"\n"+el("Estimate").textContent+"\n确认信任并执行此插件？\n"+m.plugin+"\nSHA256 "+m.digest))return;
    busy(true);
    box.hidden=true;
    info.textContent="正在提交，请勿重复操作…";
    try{
      const job=await call("submit",args);
      if(!active())return;
      showJobs([job,...jobList]);info.textContent="已提交 "+job.job;
      status.textContent=job.folder;
      jobs.scrollIntoView({block:"nearest"});
      timer=setTimeout(()=>query(),5000);
    }catch(e){info.textContent=e.message;}
    finally{if(active()){busy(false);box.hidden=false;}}
  };
  history.onchange=()=>{clearTimeout(timer);status.textContent=jobList[history.selectedIndex].folder;};
  el("Refresh").onclick=()=>query();
  el("Cancel").onclick=()=>query("cancel");
  for(const k of ["Probe","Install","Deploy"])el(k).onclick=()=>setup(k.toLowerCase());
  el("Model").onchange=selectModel;
  for(const k of ["Scope","stride","scale","Device"])el(k).oninput=estimate;
  for(const k of ["Mode","Parent"])el(k).oninput=resetResources;
  for(const k of config)el(k).oninput=()=>box.hidden=true;
  async function restore(){
    const n=++revision;
    info.textContent="";
    setConfig({root:"~/SCP-Compute"});
    if(!host.value.trim())return;
    const cfg=await call("settings");
    if(n===revision&&active())setConfig(cfg);
  }
  const [opts,profiles]=await Promise.all([api("ssh/options",{}),p?[]:api("compute",{action:"profiles",host:"localhost"})]);
  if(!active())return;
  for(const a of opts.profiles||[]){
    const addr=a.address.includes(":")?"["+a.address+"]":a.address;
    const label=a.user+"@"+addr+":"+a.port+" · 密码登录"+(a.seconds?"":"（需重登）");
    ids.set(label,a.host);
    labels.set(a.host,label);
  }
  host.value=labels.get(initial)||initial||"";
  host.disabled=false;
  if(!p){
    choices(el("Hosts"),[...new Set([...opts.hosts,...profiles.filter(h=>!/^pwd-[a-f0-9]{24}$/.test(h)),...ids.keys()])]);
    host.oninput=restore;
    el("Use").onclick=()=>back(selectedHost());
    el("Forget").onclick=async()=>{await call("forget");await restore();info.textContent="已移除本机配置，服务器文件保留";};
  }
  await restore();
  if(p&&active()){
    let list=[];
    try{list=await call("history");}catch(e){if(active())status.textContent=e.message;}
    if(!active())return;
    showJobs(list);
    await setup("probe");
  }
}
