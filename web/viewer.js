import { formatMPP, equivalentPower, api, $, esc, download, stem, hex } from "./ui.js";
import { locate } from "./sidebar.js";
import { Drawing, drawShape, contains } from "./marks.js";
import { Results } from "./results.js";
const O = OpenSeadragon;
// Limit the off-screen backing store on high-DPI monitors. Source tiles stay full resolution.
O.pixelDensityRatio = Math.min(devicePixelRatio, 1.25);
const P = (x, y) => new O.Point(x, y);
const apply = (m, [x, y]) =>
  m.slice(0, 2).map(([a, b, c]) => a * x + b * y + c);
let serial = 0;
export class Pane {
  grid = { show: false, size: 512, stride: 512, alpha: 0.42 };
  results = new Results();
  points = [];
  mode = "rgb";
  ready = false;
  tool = 0;
  hidden = false;
  constructor(app, rec) {
    this.app = app;
    this.rec = rec;
    this.meta = rec.meta;
    this.detailStart = !!this.meta.initialPoint && this.meta.overviewRevision !== 5;
    this.quick = this.detailStart;
    this.gains = Array(this.meta.channels).fill(1);
    const root = (this.root = document.createElement("div"));
    root.className = "pane";
    const navId = "nav" + ++serial;
    root.innerHTML =
      '<div class="viewer"></div><canvas class="draw"></canvas><div class="navigatorBox"><div id="' +
      navId +
      '"></div></div><div class="scaleBar"></div><div class="paneName cut" hidden>' +
      esc(this.meta.name) +
      "</div>";
    $("#panes").append(root);
    this.canvas = $(".draw", root);
    this.draw = new Drawing(this);
    this.nav = $("#" + navId, root);
    this.nav.innerHTML = '<img draggable="false"><div></div>';
    const aspect = this.meta.width / this.meta.height;
    this.nav.style.aspectRatio = aspect;
    this.nav.style[aspect > 1.1 ? "width" : "height"] = "100%";
    const jump = (e) => {
      if (!this.ready) return;
      const rect = this.nav.getBoundingClientRect();
      this.goto(
        [
          ((e.clientX - rect.x) / rect.width) * this.meta.width,
          ((e.clientY - rect.y) / rect.height) * this.meta.height,
        ],
        this.factor(),
      );
      this.changed();
    };
    this.nav.onpointerdown = (e) => {
      this.nav.setPointerCapture(e.pointerId);
      jump(e);
    };
    this.nav.onpointermove = (e) => {
      if (e.buttons === 1) jump(e);
    };
    this.v = O({
      element: $(".viewer", root),
      showNavigationControl: false,
      animationTime: 0.17,
      blendTime: 0.08,
      zoomPerScroll: 1.15,
      immediateRender: this.detailStart,
      preserveImageSizeOnResize: this.detailStart,
      constrainDuringPan: true,
      visibilityRatio: 0.4,
      minZoomImageRatio: 0.65,
      maxZoomPixelRatio: 8,
      maxImageCacheCount: 112,
      imageLoaderLimit: 6,
      timeout: 30000,
      drawer: "canvas",
      gestureSettingsMouse: {
        clickToZoom: false,
        dblClickToZoom: false,
        scrollToZoom: true,
      },
      showSequenceControl: false,
    });
    this.v.addHandler("open", () => {
      this.ready = true;
      const item = this.v.world.getItemAt(0);
      item.addHandler("fully-loaded-change", () => this.scheduleStatus(item));
      this.scheduleStatus(item);
      if (this.saved) this.goto(this.saved.xy, this.saved.f);
      else if (this.quick) this.goto(this.meta.initialPoint, 1);
      else if (this.meta.sample)
        this.v.viewport.zoomBy(1.75, null, true);
      this.changed();
      if (this.app.active !== this) this.app.active?.changed();
    });
    if (this.meta.sampled) {
      const hint = this.previewHint = document.createElement("button");
      hint.className = "floating previewHint";
      hint.textContent = "低倍抽样仅供定位 · 点击查看中心原图";
      hint.onclick = () => {
        if (!this.ready) return;
        this.goto(this.center(), 1);
        this.changed();
      };
      root.append(hint);
      this.overviewRevision = this.meta.overviewRevision || 0;
      if (this.overviewRevision === 5) hint.textContent = "全图概览 · 点击查看中心原图";
      else {
        const build = this.buildHint = document.createElement("button");
        build.className = "floating buildHint";
        build.textContent = "生成清晰全图（约数分钟）";
        build.title = "低优先级分批读取整片，约需数分钟。关闭切片可停止。";
        build.onclick = () => {
          if (this.meta.sftpOnly && !confirm("生成概览需要分批传输整片数据（约 " +
              Math.ceil(this.meta.size/1048576) + " MiB），继续吗？")) return;
          build.disabled = true;
          this.refine();
        };
        root.append(build);
      }

    }
    this.failedTiles = 0;
    const status = this.status = document.createElement("div");
    status.className = "tileStatus floating";
    status.setAttribute("role","status");
    status.setAttribute("aria-live","polite");
    const retry = this.retry = document.createElement("button");
    retry.className = "retryTile floating";
    retry.hidden = true;
    retry.onclick = () => this.load(this.mode);
    root.append(status,retry);
    const thumbnail = $("img",this.nav);
    thumbnail.onerror = () => { this.navFailed = true; this.updateStatus(); };
    thumbnail.onload = () => { this.navFailed = false; this.updateStatus(); };
    // The first level requested each pass is the target. Lower levels may
    // already cover the viewport while the target is still missing tiles.
    this.v.addHandler("update-level", ({tiledImage,level,drawArea}) => {
      if (tiledImage !== this.v.world.getItemAt(0)) return;
      if (this.area !== drawArea || level >= this.targetLevel) {
        this.area = drawArea;
        this.targetLevel = level;
        this.visibleTiles = [];
        this.scheduleStatus(tiledImage);
      }
    });
    this.v.addHandler("update-tile", ({tiledImage,tile}) => {
      if (tile.level === this.targetLevel && tiledImage === this.v.world.getItemAt(0))
        this.visibleTiles.push(tile);
    });
    this.v.addHandler("tile-load-failed", ({tiledImage}) => {
      if (tiledImage !== this.v.world.getItemAt(0)) return;
      this.failedTiles++;
      this.scheduleStatus(tiledImage);
    });
    this.v.addHandler("animation-start", () => {
      this.moving = true;
      this.updateStatus();
    });
    this.v.addHandler("animation-finish", () => {
      this.moving = false;
      this.updateStatus();
    });
    this.v.addHandler("animation", () => this.changed());
    this.v.addHandler("resize", () => this.redraw());
    for (const type of ["pointerdown", "wheel"])
      root.addEventListener(
        type,
        () => {
          if (app.active !== this) app.focus(this);
        },
        true,
      );
    root.addEventListener("contextmenu", (e) => {
      e.preventDefault();
      app.focus(this);
      app.menu(e);
    });
    root.addEventListener("pointermove", (e) => {
      if (!this.ready) return;
      const [x, y] = this.at(e);
      $("#coords").textContent = "X " + Math.round(x) + "　 Y " + Math.round(y);
      this.heat?.hover(x,y);
      const other = app.other(this);
      if (app.link && other) {
        other.cross = apply(app.map(this), [x, y]);
        other.redraw();
      }
    });
    root.addEventListener("pointerleave", () => {
      this.heat?.leave();
      const other = app.other(this);
      if (other) {
        other.cross = null;
        other.redraw();
      }
    });
    this.v.addHandler("canvas-click", e => {
      clearTimeout(this.pickTimer);
      if (!e.quick || !this.ready || this.hidden || this.tool || app.match || !rec.items.length) return;
      const xy = this.world(e.position.x,e.position.y);
      const [x,y] = xy, radius = 5 / this.factor();
      let hit = -1;
      rec.forEachIn(x-radius,y-radius,x+radius,y+radius,(a,i) => {
        if (contains(xy,a,radius)) hit = i;
      });
      if (hit<0) return;
      const item = rec.items[hit];
      // Give double-click nucleus editing priority over single-click navigation.
      this.pickTimer = setTimeout(() => {
        if (this.ready && app.active===this && !app.match && !this.tool && !this.hidden &&
            rec.items[hit]===item && !$("dialog").open) {
          app.tab = "marks";
          locate(app,hit);
        }
      },this.results.raw.nucleus_info ? 450 : 0);
    });
    for (const event of ["canvas-drag","canvas-scroll"])
      this.v.addHandler(event,()=>clearTimeout(this.pickTimer));
    root.addEventListener("dblclick", (e) => {
      clearTimeout(this.pickTimer);
      if (!this.ready || this.tool || e.target.closest(".navigatorBox")) return;
      const xy = this.at(e);
      if (app.match) {
        this.points.push(xy);
        this.redraw();
        app.pairbar();
      } else this.results.edit(this, ...xy);
    });
    this.load();
  }
  scheduleStatus(item) {
    if (this.statusFrame || item !== this.v.world.getItemAt(0)) return;
    this.statusFrame = requestAnimationFrame(() => {
      this.statusFrame = 0;
      this.updateStatus();
    });
  }
  updateStatus() {
    const tiles = this.visibleTiles;
    const failed = tiles.some(t => !t.exists && !t.loaded);
    const complete = this.ready && !this.moving && tiles.length > 0 &&
      tiles.every(t => t.loaded) && this.v.world.getItemAt(0)?.getFullyLoaded();
    const step = 2 ** (this.meta.maxLevel - this.targetLevel);
    let state = "loading", message = "正在加载当前倍率…";
    if (failed) {
      state = "error";
      message = "图块不完整";
    } else if (complete) {
      state = "ready";
      if (this.meta.sampled && step > 4 && this.overviewRevision !== 5) {
        state = "preview";
        message = "抽样预览 · 仅供定位";
      } else if (step === 1) {
        message = this.factor() > 1.01 ? "原图已加载 · 数字放大" : "原图已加载";
      } else message = "当前倍率已加载";
    }
    const loaded = complete && !failed ? this.mode : "";
    if (this.root.dataset.loaded !== loaded) this.root.dataset.loaded = loaded;
    if (this.status.textContent !== message) {
      this.status.dataset.state = state;
      this.status.textContent = message;
    }
    this.status.hidden = failed;
    this.retry.hidden = !(failed || this.navFailed);
    if (!this.retry.hidden)
      this.retry.textContent = failed ? "图块不完整 · 重新加载" : "缩略图失败 · 重试";
  }
  async refine() {
    const hint = this.previewHint;
    try {
      while (this.root.isConnected) {
        await new Promise(resolve => setTimeout(resolve, 120));
        if (!this.root.isConnected) return;
        if (this.root.hidden || !this.root.dataset.loaded) continue;
        const {progress} = await api("ssh/refine", {id:this.meta.id});
        if (!this.root.isConnected) return;
        this.buildHint.textContent = "生成全图 " + progress + "%";
        const revision = Math.floor(progress / 20);
        if (revision > this.overviewRevision) {
          this.overviewRevision = revision;
          if (!this.quick) this.load(this.mode);
        }
        if (progress === 100) {
          this.meta.overviewRevision = 5;
          if (this.app.active === this && this.app.tab === "info") this.app.refresh();
          this.buildHint.remove();
          hint.textContent = "全图概览 · 点击查看中心原图";
          if (this.quick) this.fullView(false);
          return;
        }
        hint.textContent = "抽样预览 · 正在生成清晰概览 " + progress + "% · 点击看原图";
      }
    } catch {
      this.buildHint.disabled = false;
      this.buildHint.textContent = "重试生成全图";
      hint.textContent = "仅抽样定位 · 未能生成清晰概览 · 点击看原图";
    }
  }
  fullView(home = true) {
    if (!this.quick) return this.v.viewport.goHome();
    this.quick = false;
    this.nav.parentElement.hidden = false;
    if (home) {
      this.saved = null;
      this.ready = false;
    }
    this.load(this.mode);
  }
  load(mode = "rgb") {
    this.visibleTiles = [];
    this.area = null;
    this.targetLevel = null;
    this.moving = this.navFailed = false;
    this.updateStatus();
    if (this.ready) this.saved = { xy: this.center(), f: this.factor() };
    this.mode = mode;
    const query = encodeURIComponent(mode) + (this.overviewRevision ? "&overview=" + this.overviewRevision : "");
    this.ready = false;
    const { id, width, height, tile, maxLevel } = this.meta;
    this.nav.parentElement.hidden = this.quick;
    if (!this.quick) $("img", this.nav).src =
      "/tiles/" +
      id +
      "/" +
      Math.min(maxLevel, 8) +
      "/0/0?mode=" +
      query;
    this.v.open({
      width,
      height,
      tileSize: tile,
      minLevel: this.quick ? maxLevel : Math.min(8, maxLevel),
      maxLevel,
      getTileUrl: (z, x, y) =>
        "/tiles/" +
        id +
        "/" +
        z +
        "/" +
        x +
        "/" +
        y +
        "?mode=" +
        query,
    });
  }
  destroy() {
    this.heat?.dispose();
    clearTimeout(this.pickTimer);
    this.ready = false;
    cancelAnimationFrame(this.raf);
    cancelAnimationFrame(this.statusFrame);
    this.v.destroy();
    this.root.remove();
  }
  factor() {
    return this.v.viewport.viewportToImageZoom(this.v.viewport.getZoom(true));
  }
  center() {
    const q = this.v.viewport.viewportToImageCoordinates(
      this.v.viewport.getCenter(true),
    );
    return [q.x, q.y];
  }
  world(x, y) {
    const q = this.v.viewport.viewerElementToImageCoordinates(P(x, y));
    return [q.x, q.y];
  }
  at(e) {
    const r = this.root.getBoundingClientRect();
    return this.world(e.clientX - r.left, e.clientY - r.top);
  }
  goto([x, y], f) {
    if (!this.ready) return;
    const vp = this.v.viewport;
    vp.zoomTo(vp.imageToViewportZoom(f), null, true);
    vp.panTo(vp.imageToViewportCoordinates(x, y), true);
    this.redraw();
  }
  zoom(k, x, y) {
    if (!this.ready) return;
    const vp = this.v.viewport;
    vp.zoomBy(k, x == null ? null : vp.pointFromPixel(P(x, y), true));
    vp.applyConstraints();
  }
  get power() {
    return this.meta.power || equivalentPower(this.rec.mpp);
  }
  updateScale() {
    if (!this.ready || this.app.active !== this) return;
    const f = this.factor(), power = this.power;
    const estimate = power && !this.meta.power ? "≈" : "";
    $("#scale").textContent = power
      ? estimate + (f * power).toFixed(1) + "×"
      : (100 * f).toFixed(1) + "%";
    $("#scale").title = "当前显示倍率 · 点击选择倍率";
    const label = $("#sourceScale");
    label.hidden = !power && !this.rec.mpp.some(Boolean);
    label.textContent = "原图 " + (power ? estimate + Number(power.toFixed(2)) + "× · " : "") +
      formatMPP(this.rec.mpp);
    label.title = (this.meta.power ? "文件物镜倍率" : "按 MPP 估算的等效倍率") +
      " · 原图像素尺寸（X / Y） · 点击查看文件层级";
    $(".magControl").hidden = !power;
    if (power) $("#mag").value = Math.round(f * power);
  }
  changed() {
    if (!this.ready) return;
    this.redraw();
    if (this.quick && this.factor() < 0.8) {
      if (!this.switchPending) {
        this.switchPending = true;
        requestAnimationFrame(() => {
          this.switchPending = false;
          if (this.ready && this.quick && this.factor() < 0.8) this.fullView(false);
        });
      }
      return;
    }
    if (this.previewHint) this.previewHint.hidden = this.factor() >= 0.5;
    if (this.app.active !== this) return;
    this.updateScale();
    const f = this.factor();
    const other = this.app.other(this);
    if (this.app.link && other?.ready) {
      const m = this.app.map(this);
      other.goto(
        apply(m, this.center()),
        f / Math.sqrt(Math.abs(m[0][0] * m[1][1] - m[1][0] * m[0][1])),
      );
    }
  }
  setTool(n) {
    this.draw.cancel();
    this.tool = n;
    this.root.classList.toggle("paint", !!n);
  }
  redraw() {
    if (this.raf) return;
    this.raf = requestAnimationFrame(() => {
      this.raf = 0;
      if (this.ready) this.render();
    });
  }
  render() {
    const c = this.canvas,
      w = c.clientWidth,
      h = c.clientHeight,
      dpr = Math.min(devicePixelRatio, 1.25);
    if (c.width !== Math.round(w * dpr) || c.height !== Math.round(h * dpr)) {
      c.width = Math.round(w * dpr);
      c.height = Math.round(h * dpr);
    }
    const f = this.factor(),
      [x, y] = this.center(),
      ox = w / 2 - x * f,
      oy = h / 2 - y * f;
    const box = $("div", this.nav);
    const rx = 100 / (f * this.meta.width),
      ry = 100 / (f * this.meta.height);
    Object.assign(box.style, {
      left: -ox * rx + "%",
      top: -oy * ry + "%",
      width: w * rx + "%",
      height: h * ry + "%",
    });
    const screen = ([a, b]) => [ox + a * f, oy + b * f];
    const unit = this.rec.mpp[0] || 1,
      n = (80 * unit) / f,
      k = 10 ** Math.floor(Math.log10(n));
    const length =
      [1, 2, 5, 10].reduce((a, b) =>
        Math.abs(a * k - n) < Math.abs(b * k - n) ? a : b,
      ) * k;
    const label = this.rec.mpp[0]
      ? length >= 1000
        ? length / 1000 + " mm"
        : length + " μm"
      : length + " px";
    const scale = $(".scaleBar", this.root);
    if (this.label !== label) {
      scale.innerHTML = label + "<div></div>";
      this.label = label;
    }
    scale.firstElementChild.style.width = (length * f) / unit + "px";
    const paint = !!(
      this.heat || this.grid.show ||
      this.results.layers.length ||
      this.rec.items.length ||
      this.draw.tmp ||
      this.points.length ||
      this.cross
    );
    if (!paint && !this.painted) return;
    this.painted = paint;
    const ctx = c.getContext("2d");
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    ctx.clearRect(0, 0, w, h);
    this.heat?.draw(ctx,f,ox,oy,w,h);
    this.results.draw(ctx, f, ox, oy, w, h);
    const g = this.grid;
    if (g.show && f * g.stride >= 5) {
      ctx.save();
      ctx.strokeStyle = "#18354d";
      ctx.globalAlpha = g.alpha;
      ctx.beginPath();
      for (
        let i =
          Math.max(0, Math.floor((-ox / f - g.size) / g.stride) + 1) * g.stride;
        i < Math.min(this.meta.width, (w - ox) / f);
        i += g.stride
      )
        for (
          let j =
            Math.max(0, Math.floor((-oy / f - g.size) / g.stride) + 1) *
            g.stride;
          j < Math.min(this.meta.height, (h - oy) / f);
          j += g.stride
        )
          ctx.rect(...screen([i, j]), g.size * f, g.size * f);
      ctx.stroke();
      ctx.restore();
    }
    if (!this.hidden) {
      // Include handles and measurement labels extending beyond the geometry.
      const pad = 160, colors = new Map();
      let current;
      ctx.save();
      ctx.lineWidth = 1.8;
      this.rec.forEachIn(
        (-ox - pad) / f, (-oy - pad) / f, (w - ox + pad) / f, (h - oy + pad) / f,
        (a, i) => {
          const selected = i === this.rec.sel;
          if (selected && this.draw.tmp && this.tool === 5) return;
          if (selected || (a.tool !== "固定矩形" && a.tool !== "矩形"))
            return drawShape(ctx, a, screen, this.rec.mpp, selected);
          // Keep per-shape compositing and order even for overlapping rectangles.
          if (current !== a.type) {
            current = a.type;
            if (!colors.has(current)) colors.set(current, hex(a.color));
            ctx.strokeStyle = colors.get(current);
            ctx.fillStyle = ctx.strokeStyle + "15";
          }
          const p = a.location[0], q = a.location[1];
          const x = ox + p[0] * f, y = oy + p[1] * f;
          const width = (q[0] - p[0]) * f, height = (q[1] - p[1]) * f;
          ctx.strokeRect(x, y, width, height);
          ctx.fillRect(x, y, width, height);
        },
      );
      ctx.restore();
    }
    if (this.draw.tmp)
      drawShape(ctx, this.draw.tmp, screen, this.rec.mpp, true, true);
    this.points.forEach((p, i) => {
      const [u, v] = screen(p);
      ctx.fillStyle = "#007d74";
      ctx.beginPath();
      ctx.arc(u, v, 11, 0, 7);
      ctx.fill();
      ctx.fillStyle = "white";
      ctx.font = "bold 13px Segoe UI";
      ctx.fillText(i + 1, u - 4, v + 4);
    });
    if (this.cross) {
      const [u, v] = screen(this.cross);
      ctx.strokeStyle = "#008779";
      ctx.lineWidth = 2;
      ctx.beginPath();
      ctx.moveTo(u - 14, v);
      ctx.lineTo(u + 14, v);
      ctx.moveTo(u, v - 14);
      ctx.lineTo(u, v + 14);
      ctx.stroke();
    }
  }
  capture(save = download) {
    if (!this.ready) return;
    const base = $(".viewer canvas", this.root);
    const c = document.createElement("canvas");
    c.width = base.width;
    c.height = base.height;
    const ctx = c.getContext("2d");
    ctx.drawImage(base, 0, 0);
    ctx.drawImage(this.canvas, 0, 0, c.width, c.height);
    c.toBlob((blob) => save(stem(this.meta.name) + "_view.png", blob));
  }
}
