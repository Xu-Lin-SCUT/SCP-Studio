import { $, all, api, modal, close, pick, download, on, esc, stem } from "./ui.js";
import { remoteBrowser, remoteSave, sampleIndex } from "./remote.js";

const formats = {
  pan:["PanNuke · 六通道掩膜","npy"],mat:["CoNSeP / HoVer-Net · MAT","mat"],
  hover:["HoVer-Net · JSON","json"],xml:["MoNuSeg · XML","xml"],
  csv:["NuCLS · 轮廓 CSV","csv"],mask:["NuCLS · 实例 PNG","png"],
  geo:["QuPath · GeoJSON","geojson"],coco:["COCO · 多边形 JSON","json"],
  scp:["SCP · 标注 JSON","json"],pkl:["SCP · 区域 PKL","pkl"]
};
const panNames = ["Neoplastic","Inflammatory","Connective","Dead","Epithelial"];

export function labelFile(app,apply) {
  const m=app.active.meta;
  modal("导入标注",`
    <p>当前图像　<strong>${esc(m.name)}</strong> · ${m.width} × ${m.height} px</p>
    <div class="row"><button id="localLabels" class="primary">从本机导入</button><button id="sshLabels" class="line">从 SSH 导入</button></div>
    <label><input type="checkbox" id="review"> 导入后定位到第一条标注，开始复核</label>
    <div id="labelMatches" class="muted" aria-live="polite">正在匹配同目录标注…</div>
    <p class="muted">支持 SCP、COCO、HoVer-Net JSON，GeoJSON、MAT、XML、CSV 和实例 PNG。PanNuke 可先选 images.npy，再导入 masks.npy。可信 PKL 和分析结果 JSON 会自动显示在图层中。</p>
    <div id="importStatus" role="status"></div>`);
  const opts={name:m.name,dims:[m.width,m.height]};
  const note=$("#importStatus"),review=$("#review");
  const accept=(doc,check)=>apply(doc,check && !doc?.properties);
  const active=()=>note.isConnected && $("dialog").open;
  const matches=$("#labelMatches");
  let busy=false;
  async function choose(item){
    if(busy || !active())return;
    const binary=/\.p(kl|ickle)$/i.test(item.name);
    if(binary && !confirm("PKL 存在反序列化风险。确认 "+item.name+" 来源可信且对应当前切片吗？"))return;
    const buttons=all("#localLabels,#sshLabels,#review,#labelMatches button");
    busy=true;
    buttons.forEach(b=>b.disabled=true);
    note.textContent="正在读取 "+item.name+"…";
    try{
      const params={id:m.id,name:item.name,trusted:binary};
      let doc=await api("match-labels",params);
      if(!active())return;
      if(/\.npy$/i.test(item.name)){
        if(doc.channels!==6)throw Error("这是图像数组，请从本机或 SSH 导入图像。");
        const index=await sampleIndex(note,doc,m.name);
        if(index===null || !active())return;
        doc=await api("match-labels",{...params,index});
      }
      if(!active())return;
      accept(doc,review.checked);
      if(active())close();
    }catch(e){note.textContent=e.message;}
    finally{buttons.forEach(b=>b.disabled=false);busy=false;}
  }
  api("match-labels",{id:m.id}).then(items=>{
    if(!active())return;
    matches.textContent=items.length?"同目录候选 · 点击文件导入":"同目录未找到匹配标注，可手动选择文件。";
    for(const item of items){
      const button=document.createElement("button");
      button.className="wide line";
      button.dataset.match=item.name;
      button.textContent=["同名","名称相关","需核对"][item.rank]+" · "+item.name;
      button.onclick=()=>choose(item);
      matches.append(button);
    }
    if(items.some(item=>item.rank===2)){
      const hint=document.createElement("small");
      hint.textContent="通用文件名无法确定归属，请核对图像和标注来源。";
      matches.append(hint);
    }
  }).catch(()=>{matches.textContent="无法列出同目录标注，请手动选择文件。";});
  on("sshLabels",()=>{
    const check=review.checked;
    remoteBrowser(app,"labels",(doc,image)=>image?app.open(doc.id):accept(doc,check),null,opts);
  });
  on("localLabels",()=>pick(".pkl,.pickle,.json,.geojson,.mat,.npy,.xml,.csv,.png",async f=>{
    const ext=f.name.slice(f.name.lastIndexOf(".")).toLowerCase();
    if(!active() || busy)return;
    const binary=ext===".pkl" || ext===".pickle";
    if(binary && !confirm("PKL 存在反序列化风险。确认 "+f.name+" 来源可信且对应当前切片吗？"))return;
    busy=true;
    const buttons=all("#localLabels,#sshLabels,#review,#labelMatches button");
    buttons.forEach(b=>b.disabled=true);
    note.textContent="正在读取文件…";
    try {
      let blob=f,image=false,index=0;
      if(ext===".npy"){
        const header=await f.slice(0,65536).arrayBuffer();
        const spec=await api("array-info",header);
        if(!active())return;
        image=spec.channels===3;
        index=await sampleIndex(note,spec,m.name);
        if(index===null || !active())return;
        const start=spec.offset+spec.length*index;
        if(!Number.isSafeInteger(start) || start+spec.length>f.size)throw Error("NPY 文件不完整");
        blob=new Blob([header.slice(0,spec.offset),f.slice(start,start+spec.length)]);
      }
      if(blob.size>128*1024*1024)throw Error("单个标注文件超过 128 MiB");
      const query=new URLSearchParams({ext,name:m.name,width:m.width,height:m.height,index:0});
      const doc=await api(binary?"trusted-result":image?"array-image?index="+index:"labels?"+query,await blob.arrayBuffer());
      if(!active())return;
      if(image)await app.open(doc.id);
      else accept(doc,review.checked);
      if(active())close();
    } catch(e){note.textContent=e.message;}
    finally {buttons.forEach(b=>b.disabled=false);busy=false;}
  }));
}

export function datasetSettings(app,container,choice) {
  const p=app.active,r=p.rec,m=p.meta;
  const nuc=p.results.raw.nucleus_info;
  container.innerHTML=`
    <label>来源<select class="wide" id="dsSource"><option>手工标注（忽略测量线）</option>
      ${nuc?.contour ? '<option>当前细胞核图层（含改类）</option>':""}</select></label>
    <label>格式<select id="dsFormat" class="wide">${Object.entries(formats).map(([key,[label]])=>'<option value="'+key+'">'+label+'</option>').join("")}</select></label>
    <label><input id="dsZip" type="checkbox" checked> 同时裁剪原始 RGB 图像，生成 ZIP 数据集</label>
    <div id="dsSettings">
      <div class="row"><label>边长 px<select id="dsSize"><option>256</option><option>512</option><option>1024</option></select></label>
      <label>最多图块<input id="dsLimit" style="width:80px" type="number" value="32" min="1" max="1024"></label></div>
      <div class="row"><select id="dsScale"><option value="">原图</option><option value="mpp">目标 MPP</option><option value="power">目标倍率</option></select>
      <input id="dsValue" type="number" min="0" step="any" style="width:90px" disabled></div>
      <label>划分<select id="dsSplit" class="wide"><option value="auto">按切片名稳定分组（约 8:1:1）</option><option value="train">训练</option><option value="val">验证</option><option value="test">测试</option></select></label>
      <label>组织类型<input id="dsTissue" class="wide" placeholder="PanNuke 可填写组织类型"></label>
      <p class="muted">仅当前切片，按行取有标注的图块，边界裁剪，空白补白。未标注像素当背景。同一患者的多张切片请手动指定相同分组。压缩包最大 125 MiB。</p>
    </div>
    <strong>类别映射</strong><p class="muted" id="dsHelp"></p><div id="dsMap"></div>
    <p id="dsStatus" role="status"></p><button id="dsStop" hidden>停止生成</button>
    <div class="row"><button id="dsLocal" class="line">保存到本机</button><button id="dsSSH" class="primary">导出到服务器</button></div>`;
  let doc;
  function map() {
    if ($("#dsSource").selectedIndex) {
      const props=p.results.raw.properties.nucleus_info;
      const labels=new Map(Object.entries(props).map(([n,v])=>[v.type,n]));
      doc={color_and_type:Object.fromEntries(Object.entries(props).map(([n,v])=>[n,v.color])),
        annotation:Object.fromEntries(nuc.contour.map((c,i)=>[i,{type:labels.get(Math.abs(Number(nuc.type[i]))),tool:"多边形",location:c.map(q=>Array.isArray(q[0])?q[0]:q)}]))};
    } else doc=r.export();
    const pan=$("#dsFormat").value==="pan";
    $("#dsHelp").textContent=pan?"请逐类对应，0 表示忽略。每块分别保存 images.npy、masks.npy、types.npy。":"正整数为类别编号，0 表示忽略。CSV、XML 和 GeoJSON 使用类别名称。";
    const used=new Set(Object.values(doc.annotation).map(a=>a.type));
    $("#dsMap").innerHTML=Object.keys(doc.color_and_type).map((n,i)=>{
      if(!used.has(n))return "";
      const idx=panNames.findIndex((k,j)=>k.toLowerCase()===n.toLowerCase() || ["肿瘤细胞","炎症细胞","结缔组织细胞","死亡细胞","上皮细胞"][j]===n);
      const field=pan?'<select data-label="'+esc(n)+'"><option value="0">忽略</option>'+panNames.map((k,j)=>'<option value="'+(j+1)+'" '+(j===idx?"selected":"")+'>'+k+'</option>').join("")+'</select>':
        '<input data-label="'+esc(n)+'" type="number" min="0" max="65535" style="width:90px" value="'+(n.match(/^Class (\d+)$/)?.[1] || i+1)+'">';
      return '<label class="row"><span class="grow cut">'+esc(n)+'</span>'+field+'</label>';
    }).join("") || "请先绘制或导入标注";
  }
  $("#dsSource").onchange=$("#dsFormat").onchange=map;
  $("#dsZip").onchange=e=>$("#dsSettings").hidden=!e.target.checked;
  $("#dsScale").onchange=e=>$("#dsValue").disabled=!e.target.value;
  map();
  async function run(remote) {
    const format=$("#dsFormat").value,dataset=$("#dsZip").checked;
    const options={id:m.id,token:crypto.randomUUID(),doc,format,dataset,size:+$("#dsSize").value,limit:+$("#dsLimit").value,
      split:$("#dsSplit").value,tissue:$("#dsTissue").value,calibration:r.mpp,
      mapping:Object.fromEntries(all("#dsMap [data-label]").map(el=>[el.dataset.label,+el.value]))};
    const status=$("#dsStatus"),buttons=[choice,...all("#dsLocal,#dsSSH")];
    if(dataset && $("#dsScale").value) {
      if (!(+$("#dsValue").value>0)) return status.textContent="请填写有效的目标倍率或 MPP";
      options[$("#dsScale").value]=+$("#dsValue").value;
    }
    if(Object.values(options.mapping).some(v=>!Number.isInteger(v)||v<0||v>65535))
      return status.textContent="类别编号需要 0 到 65535 之间的整数";
    if(!Object.values(options.mapping).some(v=>v>0))return status.textContent="请至少映射一个类别";
    if(Object.values(options.mapping).some(v=>v===0) && !confirm("部分已有标注的类别设为忽略，这些区域将不会导出，继续吗？")) return;
    buttons.forEach(b=>b.disabled=true);
    status.textContent="正在本机生成，请等待完成…";
    const stop=$("#dsStop");
    const token=options.token;
    stop.hidden=!dataset;
    stop.onclick=()=>api("dataset-progress",{token,cancel:true});
    const timer=setInterval(async()=>{
      const state=await api("dataset-progress",{token,cancel:!status.isConnected || !$("dialog").open});
      if(state.total)status.textContent=state.cancel?"正在停止…":"已生成 "+state.current+" / "+state.total+" 块";
    },800);
    try {
      const bytes=await api("dataset",options,true);
      if (!status.isConnected || !$("dialog").open) return;
      const name=stem(m.name)+"_"+format+(dataset?"_dataset.zip":"."+formats[format][1]);
      close();
      if(remote) await remoteSave(app,name,bytes);
      else await download(name,bytes);
    } catch(e) {status.textContent=e.message;}
    finally {clearInterval(timer);stop.hidden=true;buttons.forEach(b=>b.disabled=false);}
  }
  on("dsLocal",()=>run(false));
  on("dsSSH",()=>run(true));
}
