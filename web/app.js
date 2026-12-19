import { remoteBrowser } from "./remote.js";
import {
  api,
  init,
  $,
  all,
  on,
  esc,
  button,
  icon,
  toast,
  popup,
  modal,
  close,
  field,
  size,
  pick,
  download,
} from "./ui.js";
import { Record, tools } from "./marks.js";
import { Pane } from "./viewer.js";
import { marks, info, exportMarks, remove, fixed } from "./sidebar.js";
import { benchmark } from "./benchmark.js";

const identity = [
  [1, 0, 0],
  [0, 1, 0],
  [0, 0, 1],
];
const tabNames = ["marks", "layers", "info"];
function createPane(app, record) {
  const pane = new Pane(app, record);
  if (!record.meta.remote) return pane;
  const retry = document.createElement("button");
  retry.className = "retryTile floating";
  retry.textContent = "图块不完整 · 重新加载";
  retry.hidden = true;
  pane.root.append(retry);
  pane.v.addHandler("tile-load-failed", () => { retry.hidden = false; });
  const thumbnail = pane.nav.querySelector("img");
  thumbnail.onerror = () => { retry.hidden = false; };
  retry.onclick = () => {
    retry.hidden = true;
    pane.load(pane.mode);
  };
  return pane;
}
const app = {
  docs: new Map(),
  sessions: [],
  tab: "marks",
  fixed: [512, 512],
  tasks: {},
  get main() {
    return this.current?.left;
  },
  get side() {
    return this.current?.right;
  },
  get match() {
    return this.current?.match;
  },
  get link() {
    return this.current?.link;
  },
  map(p) {
    return p === this.main ? this.link.matrix : this.link.inverse;
  },
  other(p) {
    return this.side && !this.side.root.hidden
      ? p === this.main
        ? this.side
        : this.main
      : null;
  },
  saveTasks() {
    api("preferences", { tasks: this.tasks });
  },
  pruneDocs() {
    const used = new Set(this.sessions.flatMap(s => [s.left.meta.id,s.right?.meta.id]));
    for (const [id,record] of this.docs)
      if (!used.has(id) && !record.pending && !record.error) this.docs.delete(id);
  },
  async open(id, pair = false) {
    if (!id) return;
    const main = this.current;
    const request = this.openRequest = Symbol();
    let r = this.docs.get(id);
    if (!r) {
      const meta = await api("slide/" + id);
      if (request !== this.openRequest || (pair && main !== this.current)) return;
      r = new Record(meta, (only) => this.refresh(only), this.categories);
      this.docs.set(id, r);
    }
    if (pair && this.main) {
      if (
        this.side && (this.side.results.dirty || this.side.rec.pending || this.side.rec.error) &&
        !confirm("副图存在未保存数据，确定更换？")
      ) {
        this.pruneDocs();
        return;
      }
      this.side?.destroy();
      this.current.link = null;
      this.current.match = false;
      this.current.hide = false;
      this.current.right = createPane(this, r);
      this.pruneDocs();
      this.main.points = [];
      this.main.setTool(0);
      this.focus(this.main);
      this.pairbar();
    } else {
      let session = this.sessions.find((s) => s.left.rec === r);
      if (!session) {
        session = { left: createPane(this, r) };
        this.sessions.push(session);
      }
      this.switch(session);
    }
  },
  switch(s) {
    this.current = s;
    this.sessions.forEach((a) => {
      a.left.root.hidden = a !== s;
      if (a.right) a.right.root.hidden = a !== s || !!a.hide;
    });
    this.focus(this.main);
    this.pairbar();
    this.tabs();
  },
  tabs() {
    $("#tabs").innerHTML =
      this.sessions
        .map((s, i) => {
          const name = s.left.meta.name;
          return (
            '<div class="tab ' +
            (s === this.current ? "active" : "") +
            '"><button data-doc="' +
            i +
            '"><b>' +
            esc(name.split(".").at(-1).toUpperCase()) +
            '</b><span class="cut">' +
            esc(name) +
            "</span></button>" +
            button("close" + i, "x", "关闭切片") +
            "</div>"
          );
        })
        .join("") + button("plus", "plus", "打开切片");
    all("[data-doc]").forEach((b, i) => {
      b.onclick = () => this.switch(this.sessions[i]);
      on("close" + i, () => {
        const s = this.sessions[i];
        if (
          [s.left, s.right].some(
            (p) => p && (p.results.dirty || p.rec.error || p.rec.pending),
          ) &&
          !confirm("存在未保存数据，仍要关闭吗？")
        )
          return;
        s.left.destroy();
        s.right?.destroy();
        this.sessions.splice(i, 1);
        const used = new Set(
          this.sessions.flatMap((a) => [a.left.meta.id, a.right?.meta.id]),
        );
        for (const id of this.docs.keys())
          if (!used.has(id)) this.docs.delete(id);
        if (!this.sessions.length) {
          this.active?.draw.cancel();
          this.current = this.active = null;
          $("#tabs").innerHTML = "";
          $("#panel").innerHTML = "";
          $("#pairbar").hidden = true;
          $(".magControl").hidden = true;
          $("#status").textContent = "请选择切片";
          $("#dim").textContent =
            $("#saved").textContent =
            $("#scale").textContent =
              "";
          this.library();
          return;
        }
        this.switch(this.current === s ? this.sessions.at(-1) : this.current);
      });
    });
    on("plus", () => this.choose());
  },
  focus(p) {
    if (this.active !== p) this.active?.draw.cancel();
    this.active = p;
    for (const q of [this.main, this.side])
      if (q) q.root.classList.toggle("focus", !!this.other(p) && q === p);
    this.refresh();
    p.changed();
  },
  setTool(n) {
    if (!this.active || this.match) return;
    this.active.setTool(n);
    if (n) this.tab = "marks";
    this.refresh();
  },
  refresh(only = false) {
    const p = this.active;
    if (!p) return;
    const r = p.rec;
    $("#saved").textContent = r.error
      ? "保存冲突 · 请导出"
      : r.pending
        ? "保存中…"
        : r.rev
          ? "草稿已保存"
          : "本地工作区";
    if (only) return;
    $("#status").textContent = this.match ? "双击选择配准点" : tools[p.tool];
    $("#dim").textContent =
      p.meta.width.toLocaleString("en-US") +
      " × " +
      p.meta.height.toLocaleString("en-US") +
      " px";
    all("[data-tab]").forEach((b) =>
      b.classList.toggle("on", b.dataset.tab === this.tab),
    );
    tools.forEach((t, i) => {
      $("#tool" + i).classList.toggle("on", p.tool === i);
      $("#tool" + i).disabled = !!this.match;
    });
    $("#undo").disabled = !r.past.length;
    $("#redo").disabled = !r.future.length;
    const scroll = $("#panel").scrollTop;
    if (this.tab === "marks") marks(this);
    if (this.tab === "layers") p.results.panel(p);
    if (this.tab === "info") info(this);
    $("#panel").scrollTop = scroll;
    p.redraw();
    this.other(p)?.redraw();
  },
  async choose(pair = false) {
    const file = await api("open", { kind: "file" });
    if (file) {
      await this.open(file.id, pair);
      close();
    }
  },
  async library(pair = false) {
    clearInterval(this.libraryWatch);
    let files = await api("library");
    let history = false;
    modal(
      pair ? "选择对比切片" : "切片库",
      '<div class="row">' +
        button("librarySSH","database","","SSH 远程","line") +
        button("folder", "folder-open", "", "更换目录", "line") +
        button("browse", "plus", "", "打开文件", "primary") +
        button("reload", "refresh-cw", "刷新") +
        '</div><p id="dir" class="muted cut"></p><input id="search" class="wide" placeholder="按文件名搜索"><div id="files"></div><hr><div class="row">' +
        button("tasks", "clipboard-list", "", "导入任务表") +
        button("saveTasks", "download", "", "导出进度") +
        "</div><small>支持原版已标注 / 待标注 JSON。双击文件打开。</small>",
    );
    on("librarySSH", () => remoteBrowser(this));
    $("#dir").insertAdjacentHTML(
      "beforebegin",
      '<div class="row"><button id="currentFolder">当前目录</button><button id="history">最近打开</button></div>',
    );
    const render = () => {
      if (!$("#files") || !$("dialog").open) return;
      $("#currentFolder").classList.toggle("on", !history);
      $("#history").classList.toggle("on", history);
      $("#dir").textContent = history ? "最近 12 张本机切片" : files.folder;
      $("#files").innerHTML =
        (history ? files.history : files.files)
          .map((f) =>
            f.name.toLowerCase().includes($("#search").value.toLowerCase())
              ? '<div class="item" data-id="' +
                f.id +
                '">' +
                icon("image") +
                '<span class="grow cut">' +
                esc(f.name) +
                "</span><small>" +
                esc(this.tasks[f.name] || size(f.size)) +
                '</small><button class="icon" title="打开">' +
                icon("chevron-right") +
                "</button></div>"
              : "",
          )
          .join("") || "<p>没有匹配的切片</p>";
      all("[data-id]").forEach((b) => {
        const open = async () => {
          try {
            await this.open(b.dataset.id, pair);
            close();
          } catch (e) {
            close();
            toast(e.message);
          }
        };
        b.ondblclick = open;
        $("button", b).onclick = open;
      });
    };
    render();
    on("currentFolder", () => {
      history = false;
      render();
    });
    on("history", () => {
      history = true;
      render();
    });
    $("#search").oninput = render;
    on("browse", () => this.choose(pair));
    on("folder", async () => {
      files = (await api("open", { kind: "folder" })) || files;
      history = false;
      render();
    });
    const reload = async () => {
      files = await api("library");
      render();
    };
    on("reload", reload);
    const watch = (this.libraryWatch = setInterval(() => {
      if ($("#files") && $("dialog").open) reload();
      else clearInterval(watch);
    }, 5000));
    on("tasks", () =>
      pick(".json", async (f) => {
        const t = JSON.parse(await f.text());
        if (
          !t ||
          Array.isArray(t) ||
          typeof t !== "object" ||
          Object.values(t).some((v) => !["待标注", "已标注"].includes(v))
        )
          return alert("任务格式错误");
        this.tasks = t;
        this.saveTasks();
        render();
      }),
    );
    on("saveTasks", () => download("slide_info.json", this.tasks));
  },
  pairbar() {
    const bar = $("#pairbar");
    bar.hidden = !this.side || this.side.root.hidden;
    for (const p of [this.main, this.side])
      if (p) $(".paneName", p.root).hidden = bar.hidden;
    if (bar.hidden) return;
    bar.innerHTML = this.match
      ? "<span>双击选点 · 左 " +
        this.main.points.length +
        " / 右 " +
        this.side.points.length +
        "（至少 4 对）</span>" +
        button("back", "undo-2", "", "撤回本侧") +
        button("fit", "", "", "完成配准", "primary") +
        button("cancel", "", "", "取消")
      : button(
          "sync",
          this.link ? "unlink" : "link",
          "",
          this.link ? "取消同步" : "同坐标同步",
          this.link ? "on" : "",
        ) +
        button("match", "crosshair", "", "手动配准") +
        button("readMatrix", "upload", "", "读取 NPY") +
        (this.link ? button("writeMatrix", "download", "", "矩阵") : "") +
        '<div class="grow"></div>' +
        button("hide", "x", "隐藏副图");
    on("hide", () => {
      this.current.hide = true;
      this.side.root.hidden = true;
      this.focus(this.main);
      this.pairbar();
    });
    on("sync", () =>
      this.connect(this.link ? null : { matrix: identity, inverse: identity }),
    );
    on("match", () => {
      this.connect(null);
      this.current.match = true;
      this.main.setTool(0);
      this.side.setTool(0);
      this.pairbar();
      this.refresh();
    });
    on("cancel", () => this.connect(null));
    on("back", () => {
      this.active.points.pop();
      this.active.redraw();
      this.pairbar();
    });
    on("fit", async () => {
      const data = await api("register", {
        left: this.main.points,
        right: this.side.points,
      });
      this.connect(data);
      toast("配准点均方根误差 " + data.error.toFixed(2) + " px");
    });
    on("readMatrix", () =>
      pick(".npy", async (f) =>
        this.connect(await api("matrix/read", await f.arrayBuffer())),
      ),
    );
    on("writeMatrix", async () =>
      download("registration.npy", await api("matrix", this.link, true)),
    );
  },
  connect(data) {
    this.current.link = data;
    this.current.match = false;
    for (const p of [this.main, this.side]) {
      p.points = [];
      p.cross = null;
      p.redraw();
    }
    this.focus(this.main);
    this.pairbar();
  },
  menu(e) {
    const act = (i) => () => {
      this.tab = tabNames[i];
      this.refresh();
    };
    const imports = Object.entries({
      contour_info: "区域轮廓",
      heatmap_info: "热图",
      nucleus_diff_info: "细胞核标记结果",
      nucleus_info: "细胞核分割结果",
      all: "所有结果",
    }).map(([key, label]) => [
      "导入" + label,
      () => {
        act(1)();
        this.active.results.importFile(this.active, key);
      },
    ]);
    popup(e, [
      ...tools.map((tool, i) => [tool, () => this.setTool(i)]),
      ...imports,
      ["切换全屏模式(Q)", fullscreen],
      ["截图", () => this.active.capture()],
      ["颜色空间变换", act(2)],
      ["设置热图权重", act(1)],
      ["矩形尺寸设置", () => fixed(this)],
      ["导出标注 (Ctrl+S)", () => exportMarks(this)],
    ]);
  },
};
function fullscreen() {
  return document.fullscreenElement
    ? document.exitFullscreen()
    : document.documentElement.requestFullscreen();
}
function bind() {
  init();
  on("finishPoly", () => app.active?.draw.finish());
  on("cancelPoly", () => app.active?.draw.cancel());
  on("ssh", () => remoteBrowser(app));
  const symbols = [
    "hand",
    "square-dashed",
    "square",
    "pentagon",
    "ruler",
    "pen-tool",
  ];
  $("#tools").innerHTML =
    tools
      .map((t, i) =>
        button("tool" + i, symbols[i], t + (i === 1 ? " · 右键设置尺寸" : "")),
      )
      .join("") +
    "<hr>" +
    button("undo", "undo-2", "撤销 Ctrl+Z") +
    button("redo", "redo-2", "重做 Ctrl+Y");
  tools.forEach((t, i) => on("tool" + i, () => app.setTool(i)));
  $("#tool1").oncontextmenu = (e) => {
    e.preventDefault();
    fixed(app);
  };
  all("[data-tab]").forEach(
    (b) =>
      (b.onclick = () => {
        app.tab = b.dataset.tab;
        app.refresh();
      }),
  );
  on("undo", () => {
    app.active?.draw.cancel();
    app.active?.rec.undo();
  });
  on("redo", () => {
    app.active?.draw.cancel();
    app.active?.rec.undo(true);
  });
  on("open", () => app.choose());
  on("library", () => app.library());
  on("in", () => app.active?.zoom(1.15));
  on("out", () => app.active?.zoom(1 / 1.15));
  on("home", () => app.active?.v.viewport.goHome());
  $("#mag").oninput = (e) => {
    const p = app.active;
    if (p?.ready && p.meta.power) {
      p.goto(p.center(), Number(e.target.value) / p.meta.power);
      p.changed();
    }
  };
  on("scale", (e) => {
    const p = app.active;
    if (!p?.ready) return;
    const power = p.meta.power;
    popup(
      e,
      (power ? [1, 2, 4, 5, 10, 20, 40] : [10, 25, 50, 100, 200, 400]).map(
        (n) => [
          n + (power ? "×" : "%"),
          () => p.zoom(n / (power || 100) / p.factor()),
        ],
      ),
    );
  });
  on("capture", () => app.active?.capture());
  on("full", fullscreen);
  on("save", () => app.active && exportMarks(app));
  on("compare", (e) => {
    if (!app.main) return;
    popup(e, [
      [
        "导入相同图像",
        async () => {
          await app.open(app.main.meta.id, true);
          app.connect({ matrix: identity, inverse: identity });
        },
      ],
      ["从切片库选择", () => app.library(true)],
      ["打开对比文件", () => app.choose(true)],
      ...(app.side
        ? [
            [
              app.side.root.hidden ? "显示同步图像" : "隐藏同步图像",
              () => {
                app.current.hide = !app.side.root.hidden;
                app.switch(app.current);
              },
            ],
          ]
        : []),
    ]);
  });
  on("stats", async () => {
    const s = await api("health");
    modal(
      "本机性能",
      field("服务进程内存", size(s.rss)) +
        field("已编码瓦片缓存", size(s.bytes)) +
        field("服务端命中 / 未命中", s.hits + " / " + s.misses) +
        "<p>单窗最多保留 112 张图块。浏览器及 GPU 内存另计。</p>" +
        button("bench", "activity", "", "运行当前切片平移测试", "primary wide"),
    );
    on("bench", async () => {
      close();
      if (!app.active?.ready) return toast("请先打开切片并等待加载");
      const m = await benchmark(app.active);
      modal(
        "平移测试",
        field("平均帧率", m.fps + " FPS") +
          field("帧间隔 P95", m.p95 + " ms") +
          field("超过 50 ms 的帧", m.slow) +
          "<p>数据为当前窗口的动画回调间隔，完整分辨率图块可能仍在加载。</p>",
      );
    });
  });
  on("help", () =>
    modal(
      "阅片操作",
      "<p>左键拖动切片，滚轮以鼠标位置为中心缩放。点击下方倍率切换，右下角缩略图可跳转。右键打开常用菜单。</p><p>先选标注类别。固定框以左上角定位，右键工具设置尺寸。矩形拖动创建，面积需大于 128² px。多边形逐点点击或按住左键描边，点回起点、双击末点、按 Enter 或点击完成闭合。Esc 取消当前轮廓。</p><p>测量需长于 10 μm。使用修改工具拖动控制点。双窗配准时左右依次双击对应位置，各选至少四点。</p><p>Esc 取消绘制　Delete 删除选中项<br>Ctrl+S 导出标注　Ctrl+Z / Y 撤销 / 重做<br>Q 全屏　1–4 切换类别</p><small>科研阅片工具。草稿保存在本机，细胞核修改请另行导出。</small>",
    ),
  );
  document.addEventListener("keydown", (e) => {
    if (
      !app.active ||
      $("dialog").open ||
      e.target.matches(
        "input:not([type=range]):not([type=checkbox]),textarea",
      ) ||
      (e.target.matches("select") &&
        !e.ctrlKey &&
        e.key !== "Delete" &&
        e.key !== "Escape")
    )
      return;
    const p = app.active,
      r = p.rec,
      k = e.key.toLowerCase();
    if (p.tool === 3 && p.draw.tmp && k === "enter") {
      e.preventDefault();
      p.draw.finish();
      return;
    }
    if (app.match && k !== "escape" && k !== "q") {
      if (e.ctrlKey && k === "s") e.preventDefault();
      return;
    }
    if (e.ctrlKey && ["s", "z", "y"].includes(k)) {
      e.preventDefault();
      p.draw.cancel();
      if (k === "s") exportMarks(app);
      else r.undo(k === "y" || e.shiftKey);
    } else if (k === "delete") {
      p.draw.cancel();
      remove(r);
    } else if (k === "escape") {
      p.draw.cancel();
      $("#popup").hidden = true;
      if (app.match) app.connect(null);
    } else if (k === "q") fullscreen();
    else if (/^[1-4]$/.test(k)) {
      r.cat = Object.keys(r.cats)[+k - 1] || r.cat;
      app.refresh();
    }
  });
  window.scpUnsaved = () =>
    [...app.docs.values()].some((r) => r.pending || r.error) ||
    app.sessions.some(
      (s) =>
        s.left.results.dirty ||
        s.right?.results.dirty ||
        s.left.draw.tmp ||
        s.right?.draw.tmp,
    );
  window.onbeforeunload = (e) => {
    if (window.scpUnsaved()) {
      e.preventDefault();
      e.returnValue = true;
    }
  };
}
async function start() {
  bind();
  const query = new URLSearchParams(location.search),
    testing = query.has("benchmark");
  if (testing) {
    document.body.style.width = "1440px";
    document.body.style.height = "878px";
    $("aside").style.flexBasis = "320px";
  }
  const lib = await api("library"),
    file =
      lib.files.find(
        (f) =>
          f.name ===
          (testing
            ? query.get("benchmark") === "real"
              ? "Hamamatsu-1.ndpi"
              : "Benchmark-38k.tif"
            : query.get("file")),
      ) ||
      (!testing && lib.files[0]);
  if (testing && !file) throw Error("没有找到指定的测试切片，已取消测试");
  const pref = lib.preferences || {};
  app.tasks = pref.tasks || {};
  app.fixed = pref.fixed || [512, 512];
  app.categories = pref.cats;
  if (!testing && lib.startup) {
    try {
      if (lib.startup === "unsupported") throw Error("无法读取拖入的文件，请检查格式和路径");
      return await app.open(lib.startup);
    } catch (e) {
      toast(e.message);
      return app.library();
    }
  }
  if (!file) return app.library();
  const start = performance.now();
  await app.open(file.id);
  if (testing) {
    const { run } = await import("./benchmark.js");
    const report = await run(app, start);
    window.report = report;
    window.chrome?.webview?.postMessage(report);
  }
}
start().catch((e) => {
  toast(e.message);
  window.report = { error: e.message };
  window.chrome?.webview?.postMessage({ error: e.message });
});
