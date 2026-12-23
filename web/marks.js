import { api, stem, hex, toast } from "./ui.js";
export const tools = [
  "移动",
  "固定矩形",
  "矩形",
  "多边形",
  "测量工具",
  "修改工具",
];
const defaults = {
  肿瘤区域: [255, 0, 0, 255],
  基质区域: [0, 0, 255, 255],
  其他区域: [142, 255, 111, 255],
};
// Rectangle corners are continuous level-zero coordinates, independent of zoom.
export function rectangleSize(mark, mpp) {
  if (mark?.tool !== tools[1] && mark?.tool !== tools[2]) return null;
  const [[x,y],[u,v]] = mark.location;
  const width = Math.abs(u-x), height = Math.abs(v-y);
  const calibrated = [mpp?.[0],mpp?.[1]].every(n=>Number.isFinite(n) && n>0);
  const fmt = n => n > 0 && n < .005 ? "<0.005" : String(Number(n.toFixed(2)));
  const pair = (w,h,unit) => fmt(w)+" × "+fmt(h)+" "+unit;
  return {
    pixels: pair(width,height,"px"),
    physical: calibrated ? pair(width*mpp[0],height*mpp[1],"μm") : null,
  };
}

export function distance([a, b], mpp) {
  return Math.hypot((a[0] - b[0]) * mpp[0], (a[1] - b[1]) * mpp[1]);
}
export function validate(raw, meta) {
  if (
    typeof raw?.image_path !== "string" ||
    !raw.image_path ||
    stem(raw.image_path) !== stem(meta.name) ||
    !raw.annotation ||
    typeof raw.annotation !== "object" ||
    !raw.color_and_type ||
    typeof raw.color_and_type !== "object" ||
    Array.isArray(raw.color_and_type)
  )
    throw Error("原版标注的图像名称或字段不匹配");
  const cats = raw.color_and_type,
    items = Object.values(raw.annotation);
  if (
    !Object.keys(cats).length ||
    Object.entries(cats).some(
      ([k, c]) =>
        !k ||
        !Array.isArray(c) ||
        ![3, 4].includes(c.length) ||
        c.some((x) => !Number.isInteger(x) || x < 0 || x > 255),
    )
  )
    throw Error("无效的分类或颜色");
  for (const a of items) {
    const p = a?.location;
    if (
      typeof a?.type !== "string" ||
      !Object.hasOwn(cats, a.type) ||
      (a.tool === tools[4] &&
        a.distance !== undefined &&
        (!Number.isFinite(a.distance) || a.distance < 0)) ||
      !tools.slice(1, 5).includes(a.tool) ||
      !Array.isArray(p) ||
      (a.tool === "多边形" ? p.length < 3 : p.length !== 2) ||
      p.some(
        (q) => !Array.isArray(q) || q.length !== 2 || !q.every(Number.isFinite),
      )
    )
      throw Error("标注几何信息不完整");
    if (a.holes && (!Array.isArray(a.holes) || a.holes.some(ring=>!Array.isArray(ring) ||
        ring.length<3 || ring.some(q=>!Array.isArray(q) || q.length!==2 || !q.every(Number.isFinite)))))
      throw Error("多边形孔洞坐标错误");
    a.color = cats[a.type];
  }
  return { cats, items };
}
export class Record {
  constructor(meta, update, categories) {
    this.meta = meta;
    this.rev = meta.rev;
    this.update = update;
    this.data = meta.doc || {
      cats: structuredClone(categories || defaults),
      items: [],
      mpp: meta.mpp,
    };
    this.cat = Object.keys(this.data.cats)[0];
    this.sel = -1;
    this.past = [];
    this.future = [];
    this.queue = Promise.resolve();
    this.pending = 0;
  }
  get items() {
    return this.data.items;
  }
  get cats() {
    return this.data.cats;
  }
  get mpp() {
    return this.data.mpp;
  }
  get calibrated() {
    return this.mpp.every((v) => Number.isFinite(v) && v > 0);
  }
  get selected() {
    return this.items[this.sel];
  }
  export() {
    return {
      image_path: this.meta.path,
      color_and_type: this.cats,
      annotation: this.items.reduce((out, item, i) => {
        out["标注" + i] = item;
        return out;
      }, {}),
    };
  }
  // Controlled edits replace entire items. Other callbacks may mutate nested
  // geometry, so give them a private copy before touching a queued revision.
  replaceItems(fn) {
    this.change(fn, true);
  }
  change(fn, replaceOnly = false, onHistory = null) {
    const previous = this.data;
    this.data = replaceOnly
      ? { ...previous, items: previous.items.slice(), cats: { ...previous.cats } }
      : structuredClone(previous);
    this.past.push({data:previous, onHistory});
    if (this.past.length > 50) this.past.shift();
    this.future = [];
    fn();
    this.save();
  }
  undo(redo = false) {
    const src = redo ? this.future : this.past,
      dst = redo ? this.past : this.future;
    if (!src.length) return;
    const entry = src.pop();
    dst.push({data:this.data, onHistory:entry.onHistory});
    this.data = entry.data;
    entry.onHistory?.(redo);
    this.sel = -1;
    this.save();
  }
  save() {
    if (!Object.hasOwn(this.cats, this.cat))
      this.cat = Object.keys(this.cats)[0];
    this.bounds = this.counts = null;
    const { items, cats, mpp } = this.data;
    for (let i = 0; i < items.length; i++) {
      const a = items[i], color = cats[a.type];
      if (a.tool === tools[4] && a.distance == null && this.calibrated)
        items[i] = { ...a, color, distance: distance(a.location, mpp) };
      else if (a.color !== color) items[i] = { ...a, color };
    }
    this.pending++;
    this.update();
    const doc = this.data;
    this.queue = this.queue.then(async () => {
      try {
        const saved = await api("draft", {
          id: this.meta.id,
          rev: this.rev,
          doc,
        });
        this.rev = saved.rev;
        this.error = null;
      } catch (e) {
        this.error = e.message;
        toast(e.message);
      } finally {
        this.pending--;
        this.update(true);
      }
    });
  }
  categoryCounts() {
    if (!this.counts) {
      const counts = new Map();
      for (const a of this.items)
        counts.set(a.type, (counts.get(a.type) || 0) + 1);
      this.counts = counts;
    }
    return this.counts;
  }
  // Flat bounds preserve paint order and work for shapes spanning the viewport.
  forEachIn(left, top, right, bottom, visit) {
    const items = this.items;
    if (!this.bounds) {
      const b = this.bounds = new Float64Array(items.length * 4);
      for (let i = 0; i < items.length; i++) {
        const q = items[i].location;
        let x = q[0][0], y = q[0][1], r = x, d = y;
        for (let j = 1; j < q.length; j++) {
          x = Math.min(x, q[j][0]);
          y = Math.min(y, q[j][1]);
          r = Math.max(r, q[j][0]);
          d = Math.max(d, q[j][1]);
        }
        const k = i * 4;
        b[k] = x;
        b[k + 1] = y;
        b[k + 2] = r;
        b[k + 3] = d;
      }
    }
    const b = this.bounds;
    for (let k = 0; k < b.length; k += 4)
      if (b[k] <= right && b[k + 1] <= bottom && b[k + 2] >= left && b[k + 3] >= top)
        visit(items[k / 4], k / 4);
  }
}

export function drawShape(
  ctx,
  a,
  toScreen,
  mpp,
  selected = false,
  preview = false,
) {
  const pts = a.location.map(toScreen),
    [x, y] = pts[0],
    [x2, y2] = pts.at(-1);
  ctx.save();
  ctx.lineWidth = selected ? 2.6 : 1.8;
  ctx.strokeStyle = hex(a.color);
  ctx.fillStyle = ctx.strokeStyle + "15";
  ctx.beginPath();
  if (a.tool === tools[1] || a.tool === tools[2])
    ctx.rect(x, y, x2 - x, y2 - y);
  else {
    pts.forEach(([u, v]) => ctx.lineTo(u, v));
    if (a.tool === tools[3] && !preview) ctx.closePath();
  }
  for (const ring of a.holes || []) {
    ctx.moveTo(...toScreen(ring[0]));
    for (const q of ring.slice(1)) ctx.lineTo(...toScreen(q));
    ctx.closePath();
  }
  ctx.stroke();
  if (a.tool !== tools[4]) ctx.fill("evenodd");
  if (a.tool === tools[4]) {
    const d =
      !preview && a.distance != null
        ? a.distance
        : mpp.every(Boolean)
          ? distance(a.location, mpp)
          : a.distance;
    const txt = d
      ? d.toFixed(2) + " μm"
      : distance(a.location, [1, 1]).toFixed(1) + " px";
    ctx.font = "bold 13px Segoe UI";
    const w = ctx.measureText(txt).width;
    ctx.fillStyle = "#142c3e";
    ctx.fillRect((x + x2 - w) / 2 - 5, (y + y2) / 2 - 23, w + 10, 21);
    ctx.fillStyle = "white";
    ctx.fillText(txt, (x + x2 - w) / 2, (y + y2) / 2 - 8);
  }
  if (preview && (a.tool === tools[1] || a.tool === tools[2])) {
    const dim = rectangleSize(a, mpp);
    const label = dim.pixels + " · " + (dim.physical || "未校准");
    ctx.font = "600 12px Segoe UI, sans-serif";
    const transform = ctx.getTransform();
    const width = ctx.canvas.width / transform.a, height = ctx.canvas.height / transform.d;
    const size = Math.min(width-8,ctx.measureText(label).width+16);
    const left = Math.max(4,Math.min(width-size-4,(x+x2-size)/2));
    const top = Math.min(y,y2), bottom = Math.max(y,y2);
    const pos = Math.max(4,Math.min(height-27,top>=34 ? top-31 : bottom+8));
    ctx.fillStyle = "#142c3eee";
    ctx.fillRect(left,pos,size,23);
    ctx.fillStyle = "white";
    ctx.textAlign = "left";
    ctx.textBaseline = "middle";
    ctx.fillText(label,left+8,pos+12,Math.max(1,size-16));
  }
  if (selected || preview) {
    ctx.fillStyle = "white";
    for (const [u, v] of a.tool === tools[1] ? pts.slice(0, 1) : pts) {
      ctx.beginPath();
      ctx.arc(u, v, 4, 0, 7);
      ctx.fill();
      ctx.stroke();
    }
  }
  if (preview && a.tool === tools[3] && pts.length >= 4) {
    const near = Math.hypot(x-x2,y-y2) <= 12;
    ctx.beginPath();
    ctx.arc(x,y,12,0,2*Math.PI);
    ctx.strokeStyle = "#006756";
    ctx.fillStyle = near ? "#00bf91" : "#ffffff88";
    ctx.fill();
    ctx.stroke();
  }
  ctx.restore();
}

export class Drawing {
  constructor(pane) {
    this.p = pane;
    const c = pane.canvas;
    c.onpointerdown = (e) => this.start(e);
    c.onpointermove = (e) => this.move(e);
    c.onpointerup = (e) => this.end(e);
    c.onpointercancel = (e) => {
      if (e.pointerId === this.pointerId) this.cancel();
    };
    c.onwheel = (e) => {
      e.preventDefault();
      pane.zoom(e.deltaY < 0 ? 1.15 : 1 / 1.15, e.offsetX, e.offsetY);
    };
  }
  progress() {
    if (this.p.app.active !== this.p) return;
    const n = this.p.tool === 3 && this.tmp ? this.tmp.location.length - 1 : 0;
    document.querySelector("#polyActions").hidden = !n;
    document.querySelector("#finishPoly").disabled = n < 3;
    document.querySelector("#vertexCount").textContent = n + " 点 · 双击或回到起点";
  }
  finish() {
    if (!this.tmp || this.p.tool !== 3) return;
    if (this.tmp.location.length < 4) return toast("至少需要三个顶点");
    this.tmp.location.pop();
    this.commit();
  }
  cancel() {
    this.pointerId = null;
    this.tmp = null;
    this.progress();
    this.drag = false;
    this.p.redraw();
  }
  point(e) {
    let [x, y] = this.p.world(e.offsetX, e.offsetY);
    return [
      Math.max(0, Math.min(x, this.p.meta.width)),
      Math.max(0, Math.min(y, this.p.meta.height)),
    ];
  }
  start(e) {
    if (e.button || !this.p.ready || this.drag || !this.p.tool) return;
    const { tool, rec } = this.p,
      p = this.point(e);
    if (tool === 4 && !rec.calibrated) {
      toast("请先在「图像」中填写 X / Y 像素尺寸");
      return;
    }
    this.p.canvas.setPointerCapture(e.pointerId);
    this.pointerId = e.pointerId;
    if (tool === 5) {
      if (this.p.hidden) return toast("请先显示标注再修改");
      const limit = 10 / this.p.factor();
      let idx = -1,
        closest = limit;
      this.handle = -1;
      const [x, y] = p;
      rec.forEachIn(x-limit, y-limit, x+limit, y+limit, (a, i) => {
        const q = a.location;
        if (this.handle < 0 && contains(p, a, limit)) idx = i;
        for (let j = 0; j < (a.tool === tools[1] ? 1 : q.length); j++) {
          const d = distance([p, q[j]], [1, 1]);
          if (d < closest || (d === closest && d < limit && idx !== i)) {
            closest = d;
            idx = i;
            this.handle = j;
          }
        }
      });
      rec.sel = idx;
      rec.update();
      if (idx < 0 || this.handle < 0) return;
      this.tmp = structuredClone(rec.selected);
      this.editTarget = rec.selected;
    } else if (tool === 3 && this.tmp) {
      let q = this.tmp.location;
      if (q.length >= 4 && distance([p,q[0]],[1,1])*this.p.factor() <= 12)
        return this.finish();
      if (distance([p,q.at(-2)],[1,1])*this.p.factor() < 3) {
        if (performance.now()-this.lastClick < 500) this.finish();
        return;
      }
      q.pop();
      q.push(p, p);
    } else
      this.tmp = {
        tool: tools[tool],
        type: rec.cat,
        color: rec.cats[rec.cat],
        location: [p, p],
      };
    if (tool === 3) {
      this.lastClick = performance.now();
      this.progress();
    }
    this.drag = true;
    this.move(e);
  }
  move(e) {
    if (!this.tmp || (this.drag && e.pointerId !== this.pointerId)) return;
    const { tool } = this.p,
      p = this.point(e),
      q = this.tmp.location;
    if (tool === 3) {
      q[q.length - 1] = p;
      if (this.drag && e.buttons === 1 && distance([p,q.at(-2)],[1,1])*this.p.factor() > 8) {
        q.push(p);
        this.progress();
      }
    } else if (tool === 1 || this.tmp.tool === tools[1]) {
      const [w, h] =
        tool === 1 ? this.p.app.fixed : [q[1][0] - q[0][0], q[1][1] - q[0][1]];
      const x = Math.max(0, Math.min(p[0], this.p.meta.width - w)),
        y = Math.max(0, Math.min(p[1], this.p.meta.height - h));
      this.tmp.location = [
        [x, y],
        [x + w, y + h],
      ];
    } else q[tool === 5 ? this.handle : 1] = p;
    this.p.redraw();
  }
  end(e) {
    if (!this.drag || !this.tmp || e.button || e.pointerId !== this.pointerId) return;
    this.move(e);
    this.drag = false;
    if (this.p.tool !== 3) this.commit();
  }
  commit() {
    const { rec, tool, meta } = this.p,
      a = this.tmp,
      q = a.location;
    if (tool === 5 && this.editTarget !== rec.selected) return this.cancel();
    this.cancel();
    if (!Object.hasOwn(rec.cats, a.type)) return toast("类别已变更，请重新绘制");
    if (
      a.tool === tools[3] &&
      Math.abs(
        q.reduce((area, [x, y], i) => {
          const [u, v] = q[(i + 1) % q.length];
          return area + x * v - y * u;
        }, 0),
      ) < 1e-6
    )
      return toast("多边形不能退化为线或点");
    if (
      a.tool === tools[2] &&
      Math.abs((q[1][0] - q[0][0]) * (q[1][1] - q[0][1])) <= 128 ** 2
    )
      return toast("矩形面积需大于 128 × 128 像素");
    if (a.tool === tools[1] && (q[1][0] > meta.width || q[1][1] > meta.height))
      return toast("固定框超过图像尺寸");
    if (a.tool === tools[4] && (!rec.calibrated || distance(q, rec.mpp) <= 10))
      return toast("请先校准，测量长度需大于 10 μm");
    if (a.tool === tools[4]) a.distance = distance(q, rec.mpp);
    rec.replaceItems(() => {
      if (tool === 5) rec.items[rec.sel] = a;
      else rec.sel = rec.items.push(a) - 1;
    });
  }
}
export function contains([x, y], a, limit) {
  const q = a.location,
    [[u, v], [s, t]] = q;
  if (a.tool === tools[4]) {
    const k = Math.max(
      0,
      Math.min(
        1,
        ((x - u) * (s - u) + (y - v) * (t - v)) /
          ((s - u) ** 2 + (t - v) ** 2 || 1),
      ),
    );
    return Math.hypot(x - u - k * (s - u), y - v - k * (t - v)) < limit;
  }
  if (a.tool !== tools[3])
    return (x - u) * (x - s) <= 0 && (y - v) * (y - t) <= 0;
  let hit = false;
  for (let i = 0, j = q.length - 1; i < q.length; j = i++) {
    const [a, b] = q[i],
      [c, d] = q[j];
    if (b > y !== d > y && x < ((c - a) * (y - b)) / (d - b) + a) hit = !hit;
  }
  return hit && !(a.holes || []).some(location=>contains([x,y],{tool:tools[3],location},limit));
}
