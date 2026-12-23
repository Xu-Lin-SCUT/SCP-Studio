import { heatPanel, bindHeat } from "./heat.js";
import { inferenceDialog } from "./inference.js";
import { validate } from "./marks.js";
import { confirmCoordinates } from "./checks.js";
import { importDocument } from "./sidebar.js";
import { remoteBrowser, remoteSave } from "./remote.js";
import {
  api,
  button,
  close,
  download,
  esc,
  hex,
  modal,
  on,
  pick,
  stem,
  toast,
  $,
  all,
} from "./ui.js";
const names = {
  nucleus_info: "细胞核",
  contour_info: "区域轮廓",
  nucleus_diff_info: "核标记差异",
  heatmap_info: "热图",
};
function heatmap(map) {
  const h = map.length,
    w = map[0]?.length;
  if (!w || w * h > 32e6 || !map.every((row) => row.length === w))
    throw Error("热图必须为规则数组且不超过 3200 万像素");
  const canvas = document.createElement("canvas");
  canvas.width = w;
  canvas.height = h;
  const ctx = canvas.getContext("2d"),
    im = ctx.createImageData(w, h);
  let at = 0;
  for (const row of map)
    for (const p of row) {
      if (Array.isArray(p)) {
        im.data.set([p[0], p[1], p[2], p[3] ?? 255], at);
      } else {
        const t = Math.max(0, Math.min(1, p > 1 ? p / 255 : p));
        for (let k = 0; k < 3; k++)
          im.data[at + k] = 255 * (1.5 - Math.abs(4 * t - 3 + k));
        im.data[at + 3] = t > 0 ? 255 : 0;
      }
      at += 4;
    }
  ctx.putImageData(im, 0, 0);
  return canvas;
}
function point(p) {
  return Array.isArray(p?.[0]) ? p[0] : p;
}
function typeKey(key, value) {
  return key === "nucleus_info"
    ? String(Math.abs(Number(value)))
    : String(value);
}
export class Results {
  layers = [];
  groups = [];
  raw = { properties: {} };
  alpha = 0.48;
  nucleusRevision = 0;
  exportedRevision = 0;
  nextRevision = 0;
  get dirty() { return this.nucleusRevision !== this.exportedRevision; }
  setNucleus(group, index, value, revision) {
    group.types.get(typeKey(group.key, group.data.type[index])).count--;
    group.data.type[index] = value;
    group.types.get(typeKey(group.key, value)).count++;
    this.nucleusRevision = revision;
  }
  async importFile(p, key = "all", paired = false) {
    if (
      !confirm(
        "PKL 有反序列化风险，仅选择实验室生成且来源可信的结果文件。继续？",
      )
    )
      return;
    let data = paired
      ? await api("paired-result", { id: p.meta.id })
      : await api("open", { kind: "results" });
    if (!data) return;
    if (key !== "all")
      data = {
        properties: { [key]: data.properties?.[key] },
        [key]: data[key],
      };
    importDocument(p.app,p,data);
  }
  load(raw) {
    if (!raw?.properties) throw Error("缺少 properties");
    const groups = [],
      layers = [];
    for (const [key, name] of Object.entries(names)) {
      const data = raw[key],
        props = raw.properties[key];
      if (!data || !props) continue;
      if (key === "heatmap_info") {
        for (const [title, map] of Object.entries(data))
          layers.push({
            key,
            name,
            title,
            map: heatmap(map),
            step: Number(props.downsample) || 1,
            x: props.x ?? 0, y: props.y ?? 0, width: props.width, height: props.height, tiled: !!props.tiles,
            show: !layers.some((l) => l.key === key),
          });
        continue;
      }
      const group = {
        key,
        data,
        types: new Map(),
        cells: new Map(),
        region: key === "contour_info",
      };
      for (const [title, val] of Object.entries(props)) {
        if (!Array.isArray(val.color)) throw Error("缺少图层颜色");
        const layer = {
          key,
          name,
          title,
          color: hex(val.color),
          show: true,
          count: 0,
        };
        layers.push(layer);
        group.types.set(
          String(key === "nucleus_diff_info" ? title : val.type),
          layer,
        );
      }
      const count = (data.type || data.diff_array)?.length;
      if (
        count == null ||
        (!group.region && data.center?.length !== count) ||
        (data.contour && data.contour.length !== count)
      )
        throw Error("结果数组长度不一致");
      group.count = count;
      for (const t of data.type || data.diff_array) {
        const l = group.types.get(typeKey(key, t));
        if (!l && key === "nucleus_info") throw Error("细胞核类别未在图层属性中定义");
        if (l) l.count++;
      }
      if (!group.region)
        data.center.forEach((q, i) => {
          const [x, y] = point(q);
          if (!Number.isFinite(x) || !Number.isFinite(y))
            throw Error("细胞中心坐标无效");
          const id = Math.floor(x / 1024) + "," + Math.floor(y / 1024);
          if (!group.cells.has(id)) group.cells.set(id, []);
          group.cells.get(id).push(i);
        });
      groups.push(group);
    }
    if (!layers.length) throw Error("未找到可显示的 SCP 结果图层");
    const keys = new Set(layers.map((l) => l.key));
    if (keys.has("nucleus_info"))
      this.nucleusRevision = this.exportedRevision = ++this.nextRevision;
    this.groups = this.groups.filter((g) => !keys.has(g.key)).concat(groups);
    this.layers = this.layers.filter((l) => !keys.has(l.key)).concat(layers);
    this.raw = {
      ...this.raw,
      ...raw,
      properties: { ...this.raw.properties, ...raw.properties },
    };
  }
  *visible(g, box) {
    if (g.region) {
      for (let i = 0; i < g.count; i++) yield i;
      return;
    }
    const [l, t, r, b] = box.map((x) => Math.floor(x / 1024));
    for (let j = t; j <= b; j++)
      for (let i = l; i <= r; i++) {
        const ids = g.cells.get(i + "," + j);
        if (ids) yield* ids;
      }
  }
  draw(ctx, f, ox, oy, w, h) {
    ctx.save();
    ctx.translate(ox, oy);
    ctx.scale(f, f);
    ctx.globalAlpha = this.alpha;
    for (const l of this.layers)
      if (l.map && l.show) {
        ctx.save();
        if(l.tiled){
          ctx.beginPath();
          ctx.rect(l.x,l.y,l.width,l.height);
          ctx.clip();
          ctx.imageSmoothingEnabled=false;
        }
        ctx.drawImage(l.map,l.x,l.y,l.tiled?l.map.width*l.step:(l.width??l.map.width*l.step),
          l.tiled?l.map.height*l.step:(l.height??l.map.height*l.step));
        ctx.restore();
      }
    ctx.globalAlpha = 1;
    ctx.lineWidth = 1.5 / f;
    for (const g of this.groups) {
      if (!g.region && f < 0.08 && g.count > 20000) continue;
      const d = g.data;
      for (const i of this.visible(g, [
        -ox / f - 128,
        -oy / f - 128,
        (w - ox) / f + 128,
        (h - oy) / f + 128,
      ])) {
        const l = g.types.get(typeKey(g.key, (d.type || d.diff_array)[i]));
        if (!l?.show) continue;
        ctx.beginPath();
        ctx.strokeStyle = l.color;
        const c = d.contour?.[i];
        if (c?.length) {
          for (const p of c) ctx.lineTo(...point(p));
          ctx.closePath();
        } else if (d.center) {
          const [x, y] = point(d.center[i]);
          ctx.arc(x, y, 4 / f, 0, 7);
        }
        ctx.stroke();
      }
    }
    ctx.restore();
  }
  edit(p, x, y) {
    const g = this.groups.find((g) => g.key === "nucleus_info");
    if (!g) return;
    if (g.count > 20000 && p.factor() < 0.08) return;
    let best = Infinity,
      idx = -1;
    const tolerance = 12 / p.factor(),
      radius = Math.max(128, tolerance);
    for (const i of this.visible(g, [
      x - radius,
      y - radius,
      x + radius,
      y + radius,
    ])) {
      const [u, v] = point(g.data.center[i]),
        d = Math.hypot(x - u, y - v);
      if (g.types.get(typeKey(g.key, g.data.type[i]))?.show && d < best) {
        const contour = g.data.contour?.[i];
        if (contour?.length >= 3) {
          let inside = false;
          for (let a = 0, b = contour.length - 1; a < contour.length; b = a++) {
            const [u, v] = point(contour[a]),
              [m, n] = point(contour[b]);
            if (v > y !== n > y && x < ((m - u) * (y - v)) / (n - v) + u)
              inside = !inside;
          }
          if (!inside) continue;
        } else if (d > tolerance) continue;
        best = d;
        idx = i;
      }
    }
    if (idx < 0) return;
    const props = this.raw.properties.nucleus_info;
    modal(
      "修改细胞核类别",
      Object.values(props)
        .map(
          (v, i) =>
            '<button class="wide ' +
            (v.type == Math.abs(g.data.type[idx]) ? "on" : "") +
            '" data-n="' +
            i +
            '">' +
            esc(Object.keys(props)[i]) +
            "</button>",
        )
        .join(""),
    );
    all("[data-n]").forEach(
      (b, k) =>
        (b.onclick = () => {
          const { type: replacement, color } = Object.values(props)[k];
          const before = g.data.type[idx];
          if (Number(replacement) === Math.abs(Number(before))) return close();
          const after = Array.isArray(before) ? [-replacement] : -replacement;
          const previous = this.nucleusRevision, next = ++this.nextRevision;
          const location = g.data.contour?.[idx]?.map(point),
            type = Object.keys(props)[k],
            r = p.rec;
          // History must not retain large result buffers or modify a newly imported layer.
          const owner = new WeakRef(this), group = new WeakRef(g);
          const apply = redo => {
            const results = owner.deref(), target = group.deref();
            if (results && target && results.groups.includes(target))
              results.setNucleus(target,idx,redo ? after : before,redo ? next : previous);
          };
          r.change(() => {
            apply(true);
            if (!location || location.length < 3) return;
            if (!Object.hasOwn(r.cats, type))
              Object.defineProperty(r.cats, type, {
                value: [...color.slice(0, 3), 255],
                writable: true,
                enumerable: true,
                configurable: true,
              });
            const mark = {
              tool: "多边形",
              location,
              type,
              color: r.cats[type],
              nucleusIndex: idx,
            };
            const old = r.items.findIndex((a) => a.nucleusIndex === idx &&
              JSON.stringify(a.location) === JSON.stringify(location));
            if (old >= 0) {
              r.items[old] = mark;
              r.sel = old;
            } else r.sel = r.items.push(mark) - 1;
          }, true, apply);
          close();
          p.app.refresh();
          toast("已修改，请在图层面板导出细胞核");
        }),
    );
  }
  async exportNuclei(p,remote=false) {
    const revision = this.nucleusRevision;
    const name = stem(p.meta.name) + "_nucleus.pkl";
    const bytes = await api("nuclei",{
      properties:{nucleus_info:this.raw.properties.nucleus_info},
      nucleus_info:this.raw.nucleus_info,
    },true);
    const done = () => {
      if (revision === this.nucleusRevision) this.exportedRevision = revision;
    };
    if (remote) return remoteSave(p.app,name,bytes,done);
    if (await download(name,bytes)) done();
  }
  copyContours(p,key){
    const data=this.raw[key],props=this.raw.properties[key],r=p.rec;
    const types=new Map(Object.entries(props).map(([name,v])=>[String(v.type),[name,v.color]]));
    const cats=Object.create(null),annotation=[];
    let skipped=0;
    for(const [i,ring] of data.contour.entries()){
      const entry=types.get(typeKey(key,data.type[i]));
      if(!entry||!Array.isArray(ring)||ring.length<3){skipped++;continue;}
      const [name,rgb]=entry,color=[...rgb.slice(0,3),255];
      let type=name,n=1;
      while(Object.hasOwn(r.cats,type)||Object.hasOwn(cats,type)){
        const old=Object.hasOwn(cats,type)?cats[type]:r.cats[type];
        if(old.slice(0,3).join()===color.slice(0,3).join())break;
        type=name+" ("+(++n)+")";
      }
      cats[type]=color;
      annotation.push({type,tool:"多边形",location:ring.map(q=>[...point(q)])});
    }
    if(!annotation.length)throw Error("没有可转换的轮廓，单独的中心点不能恢复边界");
    const raw={image_path:p.meta.name,color_and_type:cats,annotation};
    const doc=validate(raw,p.meta);
    if(!confirmCoordinates(raw,p.meta)||!confirm("追加 "+annotation.length+" 个多边形，跳过 "+skipped+" 条缺少类别或轮廓的结果。保留原图层并隐藏，可撤销标注追加。继续吗？"))return;
    p.draw.cancel();p.app.tab="marks";
    for(const l of this.layers)if(l.key===key)l.show=false;
    r.replaceItems(()=>{
      r.sel=r.items.length;
      r.data.cats={...r.cats,...doc.cats};
      for(const item of doc.items)r.items.push(item);
      r.cat=doc.items[0].type;
    });
    p.hidden=false;p.changed();p.app.refresh();
    toast("已追加 "+annotation.length+" 条可编辑标注，修改后请另存 JSON 或重新导出 PKL");
  }
  panel(p) {
    const grid = p.grid;
    $("#panel").innerHTML =
      '<div class="block">'+button("inference","","本机环境、GPU、服务器与 Slurm","模型推理","primary wide")+'</div>'+
      heatPanel(p) +
      '<div class="block"><h3>分析结果</h3><div class="row" style="margin-top:12px">' +
      button("json", "upload", "", "导入 JSON", "line grow") +
      button("pkl", "database", "", "导入 PKL", "line grow") +
      '</div>' + button("sshResults","","","从 SSH 导入 JSON / PKL","line wide") +
      '<p class="muted" style="margin-top:10px">自动识别标注和分析结果 JSON。标注会切换到「标注」页，分析结果在此叠加显示。切到移动工具后双击核中心修改分类。</p></div>' +
      '<div class="block"><div class="row">' +
      button("resultDir", "folder-open", "", "结果目录", "line grow") +
      button("autoResult", "file-check-2", "", "同名 PKL", "line grow") +
      '</div><p class="muted" style="overflow-wrap:anywhere">在本机结果目录中查找 ' + esc(stem(p.meta.name)) + '.pkl</p><h3 style="margin-top:12px">结果图层</h3>' +
      this.layers
        .map(
          (l, i) =>
            '<label class="field"><input type="checkbox" data-layer="' +
            i +
            '" ' +
            (l.show ? "checked" : "") +
            '><span class="grow cut">' +
            esc(l.title) +
            "</span><small>" +
            l.name +
            " " +
            (l.count ?? "") +
            "</small></label>",
        )
        .join("") +
      (this.layers.length ? "" : p.heat ? '<p class="muted">数值热图已导入，请在上方调整。</p>' : '<p class="muted">暂未导入结果</p>') +
      (this.layers.some((l) => l.map)
        ? button("heatLegacy","","","将当前热图转为可调数值图","line wide")+'<label>热图权重<input id="alpha" type="range" min="0" max="1" step=".01" value="' +
          this.alpha +
          '"></label>'
        : "") +
      ["contour_info","nucleus_info"].map(key=>this.raw[key]?.contour?.length
        ?button("copy_"+key,"","追加到标注页，保留原图层","复制"+names[key]+"到标注页","line wide"):"").join("")+
      (this.raw.nucleus_info
        ? button("nexport", "download", "", "导出细胞核 PKL", "line wide") + button("nssh","","","导出细胞核到服务器","line wide")
        : "") +
      (this.raw.status
        ? '<p class="muted" style="overflow-wrap:anywhere">' +
          esc(JSON.stringify(this.raw.status)) +
          "</p>"
        : "") +
      '</div><div class="block"><label><input type="checkbox" id="grid" ' +
      (grid.show ? "checked" : "") +
      ">图像块网格</label>" +
      ["size", "stride", "alpha"]
        .map(
          (key, i) =>
            '<label class="field">' +
            ["边长 (px)", "步长 (px)", '<span style="white-space:nowrap">不透明度</span>'][i] +
            '<input type="' +
            (i === 2 ? 'range" min="0" max="1" step=".01' : 'number" min="1') +
            '" style="width:55%" id="g' +
            key +
            '" value="' +
            grid[key] +
            '"></label>',
        )
        .join("") +
      "</div>";
    bindHeat(p);
    const apply = data => importDocument(p.app, p, data);
    on("inference",()=>inferenceDialog(p,apply));
    for(const key of ["contour_info","nucleus_info"])on("copy_"+key,()=>{
      try{this.copyContours(p,key);}catch(e){toast(e.message);}
    });
    on("json", () => pick(".json", async f => apply(JSON.parse(await f.text()))));
    on("sshResults", () => remoteBrowser(p.app, "results", apply));
    on("pkl", () => this.importFile(p));
    on("resultDir", async () => {
      const s = await api("result-folder", {});
      if (s.folder) toast("结果目录 " + s.folder);
    });
    on("autoResult", () => this.importFile(p, "all", true));
    on("nexport", () => this.exportNuclei(p));
    on("nssh", () => this.exportNuclei(p,true));
    all("[data-layer]").forEach(
      (b, i) =>
        (b.onchange = () => {
          if (this.layers[i].map && b.checked) {
            if(p.heat){p.heat.show=false;p.heat.leave();$("#heatOn").checked=false;}
            all("[data-layer]").forEach((box, j) => {
              if (this.layers[j].map && j !== i)
                box.checked = this.layers[j].show = false;
            });
          }
          this.layers[i].show = b.checked;
          p.redraw();
        }),
    );
    if ($("#alpha"))
      $("#alpha").oninput = (e) => {
        this.alpha = +e.target.value;
        p.redraw();
      };
    $("#grid").onchange = (e) => {
      grid.show = e.target.checked;
      p.redraw();
    };
    for (const k of ["size", "stride", "alpha"])
      $("#g" + k).oninput = (e) => {
        if (e.target.value && e.target.validity.valid) {
          grid[k] = +e.target.value;
          p.redraw();
        }
      };
  }
}
