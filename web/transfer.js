import { $, modal, close, toast, esc, on } from "./ui.js";
import { tools } from "./marks.js";

// Both records use level-zero image coordinates, independent of viewport zoom.
export function projectMark(mark, matrix, meta) {
  const [[a,b,c],[d,e,f]]=matrix;
  let outside=false;
  function map([x,y]){
    let u=a*x+b*y+c,v=d*x+e*y+f;
    if(!Number.isFinite(u)||!Number.isFinite(v))throw Error("配准矩阵或标注坐标无效");
    if(u< -1e-7 || u>meta.width+1e-7 || v< -1e-7 || v>meta.height+1e-7)outside=true;
    return [Math.min(meta.width,Math.max(0,u)),Math.min(meta.height,Math.max(0,v))];
  }
  const out={...mark};
  // A measurement and the original result-layer index belong to the source.
  delete out.distance;
  delete out.nucleusIndex;
  let points=mark.location;
  if(mark.tool===tools[1] || mark.tool===tools[2]){
    const [[x,y],[r,t]]=points;
    if(Math.abs(b*(t-y))>1e-7 || Math.abs(d*(r-x))>1e-7){
      out.tool=tools[3];
      points=[[x,y],[r,y],[r,t],[x,t]];
    }else if(mark.tool===tools[1] && (a!==1 || e!==1)){
      out.tool=tools[2];
    }
  }
  out.location=points.map(map);
  if(mark.holes)out.holes=mark.holes.map(ring=>ring.map(map));
  return outside?null:out;
}

function signature(a){
  return JSON.stringify([a.type,a.tool,a.location,a.holes,a.description]);
}

export function planTransfer(source,target,matrix,scope,category){
  const items=[],cats=new Map(),seen=new Set(target.items.map(signature));
  let skipped=0,duplicates=0;
  const sourceItems=scope==="selected"?(source.selected?[source.selected]:[]):source.items;
  for(const mark of sourceItems){
    if(scope==="category" && mark.type!==category)continue;
    const item=projectMark(mark,matrix,target.meta);
    if(!item){skipped++;continue;}
    const key=signature(item);
    if(seen.has(key)){duplicates++;continue;}
    seen.add(key);
    const name=item.type;
    if(!Object.hasOwn(target.cats,name) && !cats.has(name))
      cats.set(name,source.cats[name].slice());
    item.color=cats.get(name) || target.cats[name];
    items.push(item);
  }
  return {items,cats,duplicates,skipped};
}

function preview(target,items){
  const canvas=$("#transferPreview"),{width,height}=target.meta;
  const scale=Math.min(440/width,190/height);
  canvas.width=Math.max(1,Math.round(width*scale))*2;
  canvas.height=Math.max(1,Math.round(height*scale))*2;
  canvas.style.width=canvas.width/2+"px";
  const ctx=canvas.getContext("2d"),img=$("img",target.nav);
  if(img?.complete && img.naturalWidth && !target.quick)
    ctx.drawImage(img,0,0,canvas.width,canvas.height);
  else {ctx.fillStyle="#dae2e5";ctx.fillRect(0,0,canvas.width,canvas.height);}
  const sx=canvas.width/width,sy=canvas.height/height;
  ctx.lineWidth=3;
  ctx.strokeStyle="#00675e";
  ctx.fillStyle="rgba(0,218,169,.3)";
  function path(points){
    for(let i=0;i<points.length;i++){
      const [x,y]=points[i];
      if(i===0)ctx.moveTo(x*sx,y*sy);
      else ctx.lineTo(x*sx,y*sy);
    }
    if(points.length>2)ctx.closePath();
  }
  for(const a of items){
    ctx.beginPath();
    if(a.tool===tools[1] || a.tool===tools[2]){
      const [[x,y],[r,b]]=a.location;
      ctx.rect(x*sx,y*sy,(r-x)*sx,(b-y)*sy);
    }else path(a.location);
    for(const ring of a.holes || [])path(ring);
    if(a.tool!==tools[4])ctx.fill("evenodd");
    ctx.stroke();
  }
}

export function transferDialog(app){
  const left=app.main,right=app.side,link=app.link;
  if(!left || !right || !link)return toast("请先配准或开启同坐标同步");
  if(left.rec===right.rec || left.meta.id===right.meta.id)return toast("两窗共用同一份标注，无需迁移");
  if(left.draw.tmp || right.draw.tmp)return toast("请先完成或取消正在绘制的标注");
  const identity=link.matrix.every((row,i)=>row.every((x,j)=>x===Number(i===j)));
  const direction=(a,b)=>esc(a.meta.name)+" → "+esc(b.meta.name);
  modal("迁移标注",`
    <label>方向<select class="wide" id="transferDir">
      <option value="left">左 → 右　${direction(left,right)}</option>
      <option value="right">右 → 左　${direction(right,left)}</option>
    </select></label>
    <div class="row"><select id="transferScope" aria-label="迁移范围">
      <option value="all">全部标注</option><option value="selected">当前选中项</option>
      <option value="category">指定类别</option></select>
      <select id="transferCat" aria-label="标注类别" hidden></select></div>
    <p id="transferHint" class="muted"></p>
    <canvas id="transferPreview" aria-label="目标图上的迁移预览"></canvas>
    <p id="transferStatus" role="status"></p>
    <small>绿色为新增标注预览。保留两边已有标注，同名类别沿用目标颜色。仅复制标注列表，结果图层不随之迁移。请核对组织位置。</small>
    <div class="row"><button class="line" id="transferCancel">取消</button><button class="primary grow" id="transferApply">追加到目标图</button></div>`);
  const dir=$("#transferDir"),scope=$("#transferScope"),cat=$("#transferCat"),apply=$("#transferApply");
  const hint=$("#transferHint"),status=$("#transferStatus");
  let source,target,plan,from,to;
  function update(){
    cat.hidden=scope.value!=="category";
    from=source.rec.data;to=target.rec.data;
    apply.disabled=true;
    plan=planTransfer(source.rec,target.rec,app.map(source),scope.value,cat.value);
    const count=plan.items.length;
    preview(target,plan.items);
    const mode=identity?"同坐标复制，仅适用于已对齐的图像": "使用当前配准矩阵";
    hint.textContent=mode+"。目标图已有 "+target.rec.items.length+" 条。";
    status.textContent="可追加 "+count+" 条 · 越界跳过 "+plan.skipped+" 条 · 重复跳过 "+plan.duplicates+" 条";
    if(!source.rec.items.length)status.textContent="来源图暂无标注，请先绘制、导入或切换方向。";
    if(target.rec.error)status.textContent="目标图有保存冲突，请先导出并处理冲突。";
    apply.disabled=!count || !!target.rec.error;
    apply.textContent="追加 "+count+" 条到"+(target===right?"右":"左")+"图";
  }
  function selectDirection(){
    source=dir.value==="left"?left:right;
    target=source===left?right:left;
    scope.value="all";
    scope.querySelector('[value=selected]').disabled=!source.rec.selected;
    cat.replaceChildren(...Array.from(source.rec.categoryCounts(),([name,n])=>new Option(name+" ("+n+")",name)));
    update();
  }
  dir.value=(!left.rec.items.length && right.rec.items.length) ||
    (app.active===right && right.rec.items.length)?"right":"left";
  dir.onchange=selectDirection;
  scope.onchange=cat.onchange=update;
  on("transferCancel",close);
  on("transferApply",()=>{
    if(app.link!==link || app.main!==left || app.side!==right || source.rec.data!==from ||
       target.rec.data!==to || target.rec.error){
      close();return toast("切片、配准或标注已变化，请重新预览");
    }
    const r=target.rec,first=r.items.length;
    apply.disabled=true;
    r.replaceItems(()=>{
      r.data.cats={...r.cats,...Object.fromEntries(plan.cats)};
      r.data.items=r.items.concat(plan.items);
      r.sel=plan.items.length===1?first:-1;
    });
    close();
    target.hidden=false;
    target.setTool(0);
    app.tab="marks";
    app.focus(target);
    toast("已追加 "+plan.items.length+" 条标注，Ctrl+Z 可撤销本次迁移");
  });
  selectDirection();
}
