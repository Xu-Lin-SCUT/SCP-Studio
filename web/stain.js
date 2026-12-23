import {api} from "./ui.js";

const schemes={
  he:["HE",["苏木精 H","伊红 E"]],
  ihc:["IHC · H-DAB",["苏木精 H","DAB"]],
  pas:["H-PAS",["苏木精 H","PAS"]],
  masson:["Masson · 近似",["蓝色组分","红色组分","中性深色组分"]],
  hed:["HED · 兼容模式",["苏木精 H","伊红 E","DAB"]],
  unknown:["未知 · 两组分",["组分 1","组分 2"]]
};
const methods={fixed:"固定参考矩阵",adaptive:"自适应 · 全片概览",custom:"自定义矩阵"};
const format=m=>m.map(row=>row.join(", ")).join("\n");

export function stainControls(p,root,hint){
  root.innerHTML=`
    <label>染色方案<select id="stainScheme" class="wide"></select></label>
    <label>显示通道<select class="wide" id="mode"></select></label>
    <div id="odControls">
      <label>分离方式<select id="stainMethod" class="wide"></select></label>
      <label><input type="checkbox" id="stainGray"> 灰度浓度图 · 越亮越强</label>
      <div id="customOD" hidden>
        <small>按通道顺序每行填写 R、G、B 三个吸光度值，用逗号或空格分隔。</small>
        <textarea id="odRows" class="wide" rows="3" aria-label="光密度矩阵"></textarea>
        <button id="applyOD" class="line wide">应用矩阵</button>
      </div>
      <details id="matrixDetails"><summary>当前分离矩阵</summary><pre style="white-space:pre-wrap;font-size:12px"></pre></details>
    </div>
    <small id="odStatus" role="status"></small>
    <p class="muted">分离结果是 RGB 估计值，不改变原片或模型输入。选择方案不会修改染色记录。</p>`;
  const el=id=>root.querySelector("#"+id);
  const scheme=el("stainScheme"),method=el("stainMethod"),mode=el("mode"),gray=el("stainGray"),rows=el("odRows"),note=el("odStatus");
  const state=p.stainState??={scheme:"he",method:"fixed",channel:"rgb",gray:false,custom:{},revision:0};
  const choose=(box,list,v)=>{box.replaceChildren(...list.map(([k,t])=>new Option(t,k)));box.value=v;};
  choose(scheme,Object.entries(schemes).map(([k,[t]])=>[k,t]),state.scheme);
  gray.checked=state.gray;
  function controls(){
    const k=scheme.value,channels=schemes[k][1];
    choose(method,Object.entries(methods).filter(([key])=>key==="fixed"?k!=="unknown":key==="adaptive"?channels.length===2:true),state.method);
    choose(mode,[["rgb","原始 RGB"],...channels.map((t,i)=>[String(i),t]),...(k==="he"?[["norm","HE 染色标准化"]]:[])],state.channel);
    rows.value=state.custom[k]||"";
    show();
  }
  function show(){
    el("odControls").hidden=mode.value==="norm";
    el("customOD").hidden=method.value!=="custom";
    el("matrixDetails").hidden=!state.matrix;
    el("matrixDetails").querySelector("pre").textContent=state.matrix?format(state.matrix):"";
    note.textContent=mode.value==="norm"?"整片共用 HE 标准化参数，独立于通道分离矩阵。":
      ({masson:"近似分离红、蓝和中性深色，需核对实验室配方。",ihc:"仅适合苏木精复染、DAB 显色的 IHC。",unknown:"组分没有确定的染料名称。",hed:"兼容旧版三染料预览，分离出颜色不代表存在该染料。"}[scheme.value]||"");
  }
  function display(){
    const ch=state.channel;
    const value=["rgb","norm"].includes(ch)?ch:["od",ch,+state.gray,state.matrix.flat().join(",")].join(":");
    if(p.mode!==value)p.load(value);
  }
  async function update(){
    const rev=++state.revision;
    show();
    const k=scheme.value,which=method.value;
    const payload={id:p.meta.id,scheme:k,method:which};
    if(which==="custom"){
      payload.rows=rows.value.trim().split(/\r?\n/).map(line=>line.trim().split(/[,\s，]+/).map(Number));
    }
    try{
      if(!["rgb","norm"].includes(mode.value)||which==="custom"){
        const matrix=await api("stain-matrix",payload);
        if(!root.isConnected||state.revision!==rev)return;
        state.matrix=matrix;
        if(which==="custom")state.custom[k]=rows.value;
      }
      Object.assign(state,{method:which,channel:mode.value,gray:gray.checked});
      display();show();
      if(which==="custom")note.textContent="矩阵已应用。"+note.textContent;
    }catch(e){
      if(!root.isConnected||state.revision!==rev)return;
      state.channel=mode.value="rgb";state.matrix=null;state.method=which;
      display();show();note.textContent=e.message+"。当前显示原始 RGB。";
    }
  }
  function reset(k){
    Object.assign(state,{scheme:k,method:k==="unknown"?"adaptive":"fixed",channel:"rgb",matrix:null});
    scheme.value=k;controls();update();
  }
  scheme.onchange=()=>{state.manual=true;reset(scheme.value);};
  method.onchange=async()=>{
    state.manual=true;
    if(method.value==="custom"&&!rows.value){
      const rev=++state.revision,k=scheme.value;
      try{
        const m=state.matrix||await api("stain-matrix",{id:p.meta.id,scheme:k==="unknown"?"he":k,method:"fixed"});
        if(!root.isConnected||state.revision!==rev)return;
        rows.value=format(m);
      }catch(e){note.textContent=e.message;return;}
    }
    update();
  };
  mode.onchange=gray.onchange=()=>{state.manual=true;update();};
  el("applyOD").onclick=update;
  controls();
  hint.then(result=>{
    if(!root.isConnected||state.manual)return;
    const k=({HE:"he",IHC:"ihc","H-DAB":"ihc",DAB:"ihc",Masson:"masson",PAS:"pas"})[result.label]||"unknown";
    if(k!==state.scheme)reset(k);
    if(result.label==="IF")note.textContent="仅取得合成图，不能从 RGB 恢复荧光采集通道。";
  });
}
