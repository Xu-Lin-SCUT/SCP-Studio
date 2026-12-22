import { confirmCoordinates } from "./checks.js";
import { remoteSave } from "./remote.js";
import {
  $,
  all,
  button,
  esc,
  hex,
  rgba,
  icon,
  on,
  modal,
  close,
  download,
  popup,
  toast,
  field,
  formatMPP,
  equivalentPower,
  size,
  stem,
  api,
} from "./ui.js";
import { datasetSettings, labelFile } from "./dataset.js";
import { validate, tools } from "./marks.js";

function category(app, r, old) {
  const remember = () => {
    app.categories = structuredClone(r.cats);
    api("preferences", { cats: r.cats });
  };
  modal(
    old ? "编辑标注类别" : "新增标注类别",
    '<div class="row"><input id="label" class="grow" placeholder="类别名称" maxlength="64" value="' +
      esc(old || "") +
      '"><input type="color" id="color" value="' +
      (old ? hex(r.cats[old]) : "#e99031") +
      '"></div><div class="row"><button id="sampleColor" class="line">从玻片取色</button><span id="colorValue"></span></div><div class="row">' +
      (old ? button("removeCat", "trash-2", "", "删除类别", "danger") : "") +
      '<div class="grow"></div>' +
      button("applyCat", "", "", "确定", "primary") +
      '</div><p id="catError" class="danger"></p>',
  );
  const colorInput = $("#color");
  colorInput.oninput = () => $("#colorValue").textContent = colorInput.value.toUpperCase();
  if (colorInput.value) colorInput.oninput();
  on("sampleColor", () => {
    const p = app.active;
    if (!p?.ready) return toast("请先打开玻片");
    const dialog = $("dialog");
    dialog.close();
    const root = p.root;
    const old = root.style.cursor;
    root.classList.add("sampling");
    function finish() {
      root.classList.remove("sampling");
      root.style.cursor = old;
      document.removeEventListener("pointerdown",sample,true);
      document.removeEventListener("keydown",cancel,true);
      dialog.showModal();
    }
    function cancel(e) {
      if (e.key === "Escape") { e.preventDefault(); e.stopPropagation(); finish(); }
    }
    function sample(e) {
      e.preventDefault();
      e.stopPropagation();
      try {
        const canvas = $(".viewer canvas",root), box = canvas.getBoundingClientRect();
        const x = Math.floor((e.clientX-box.left)*canvas.width/box.width);
        const y = Math.floor((e.clientY-box.top)*canvas.height/box.height);
        if (!root.contains(e.target) || x<0 || y<0 || x>=canvas.width || y>=canvas.height) return;
        const pixel = canvas.getContext("2d").getImageData(x,y,1,1).data;
        if (pixel[3]) { colorInput.value=hex(Array.from(pixel)); colorInput.oninput(); }
      } finally { finish(); }
    }
    document.addEventListener("pointerdown",sample,true);
    document.addEventListener("keydown",cancel,true);
    toast("点击玻片取当前显示颜色，Esc 取消");
  });
  on("applyCat", () => {
    const k = $("#label").value.trim(),
      color = rgba($("#color").value);
    if (!k || (k !== old && Object.hasOwn(r.cats, k)) || k === "__proto__") {
      $("#catError").textContent = "请输入不重复的类别名称";
      return;
    }
    if (
      Object.entries(r.cats).some(
        ([name, c]) => name !== old && hex(c) === hex(color),
      )
    ) {
      $("#catError").textContent = "此颜色已被使用，请选择另一种颜色";
      return;
    }
    app.active.draw.cancel();
    r.replaceItems(() => {
      if (old) {
        r.data.cats = Object.fromEntries(
          Object.entries(r.cats).map(([a, c]) =>
            a === old ? [k, color] : [a, c],
          ),
        );
        r.items.forEach((a, i) => {
          if (a.type === old) r.items[i] = { ...a, type: k, color };
        });
      } else r.cats[k] = color;
      r.cat = k;
    });
    remember();
    close();
  });
  on("removeCat", () => {
    if (
      Object.keys(r.cats).length <= 1 ||
      r.items.some((a) => a.type === old)
    ) {
      $("#catError").textContent = "请至少保留一个类别，正在使用的类别不能删除";
      return;
    }
    app.active.draw.cancel();
    r.replaceItems(() => delete r.cats[old]);
    remember();
    close();
  });
}
export function remove(r) {
  if (!r.selected) return;
  r.replaceItems(() => {
    r.items.splice(r.sel, 1);
    r.sel = -1;
  });
}
export function importDocument(app, pane, raw, review = false) {
  const r = pane.rec;
  if (app.active !== pane) return toast("已切换切片，请重新导入标注或结果");
  if (!raw || typeof raw !== "object" || Array.isArray(raw))
    throw Error("请选择 SCP 标注或分析结果 JSON");
  if (Object.hasOwn(raw, "annotation") || Object.hasOwn(raw, "color_and_type")) {
    const doc = validate(raw, r.meta);
    if (!confirmCoordinates(raw,r.meta)) return;
    if (r.items.length && !confirm("覆盖当前标注？可用 Ctrl+Z 撤销。")) return;
    pane.draw.cancel();
    app.tab = "marks";
    r.replaceItems(() => {
      Object.assign(r.data, doc);
      r.sel = -1;
      r.cat = Object.keys(doc.cats)[0];
    });
    if (review && r.items.length) locate(app, 0);
    toast("已导入 " + r.items.length + " 条标注");
    return;
  }
  if (!raw.properties) throw Error("未识别为 SCP 标注或分析结果。任务表请在切片库导入。");
  if (review) throw Error("这是分析结果，请选择标注 JSON 进行复核");
  if (!confirmCoordinates(raw,r.meta)) return;
  if (pane.results.dirty && raw.nucleus_info && !confirm("替换尚未导出的细胞核修改？")) return;
  pane.results.load(raw);
  if(raw.heatmap_info && pane.heat){pane.heat.show=false;pane.heat.leave();}
  app.tab = "layers";
  app.refresh();
}
export function locate(app, i) {
  const p = app.active,
    r = p.rec,
    a = r.items[i];
  if (!a) return;
  r.sel = i;
  p.draw.cancel();
  let l = Infinity,
    t = Infinity,
    right = -Infinity,
    bottom = -Infinity;
  for (const [x, y] of a.location) {
    l = Math.min(l, x);
    right = Math.max(right, x);
    t = Math.min(t, y);
    bottom = Math.max(bottom, y);
  }
  const width = p.root.clientWidth, height = p.root.clientHeight;
  // Fit the full extent with context. Avoid automatic digital enlargement.
  const factor = Math.min(1, 0.72 * width / Math.max(1,right-l),
    0.72 * height / Math.max(1,bottom-t));
  p.hidden = false;
  const xy = [(l + right) / 2, (t + bottom) / 2];
  if (p.ready) p.goto(xy,factor);
  else p.saved = {xy,f:factor};
  p.changed();
  app.refresh();
  $("#panel .item.active")?.scrollIntoView({ block: "nearest" });
}
export async function exportMarks(app, saveAs = false, remote = false) {
  const r = app.active.rec, snapshot = r.data;
  const name = stem(r.meta.name) + "_annotation.json", doc = r.export();
  const done = () => {
    if (r.data === snapshot && r.items.length && Object.hasOwn(app.tasks, r.meta.name)) {
      app.tasks[r.meta.name] = "已标注";
      app.saveTasks();
    }
  };
  if (remote) {
    doc.image_path = r.meta.name;
    return remoteSave(app, name, doc, done);
  }
  if (await download(name, doc, saveAs)) done();
}

export function exportOptions(app) {
  const p = app.active, r = p.rec, base = stem(r.meta.name);
  const polygons = r.items.filter(a => a.tool === tools[3]).length;
  const regions = r.items.filter(a => tools.slice(1,4).includes(a.tool)).length;
  modal("导出标注与结果", `
    <label>导出内容<select class="wide" id="exportKind">
      <option value="marks">手工标注 JSON（${r.items.length} 条）</option>
      <option value="dataset">数据集 ZIP / 其他标注格式</option>
      <option value="contour_info" ${regions ? "" : "disabled"}>区域 PKL（${regions} 个区域）</option>
      <option value="nucleus_info" ${polygons ? "" : "disabled"}>手绘细胞核 PKL（${polygons} 个多边形）</option>
      ${p.results?.raw.nucleus_info ? '<option value="edited">图层中的细胞核 PKL</option>' : ""}
      <option value="view">当前视野 PNG</option>
      <option value="tasks">任务进度 JSON</option>
      ${app.link ? '<option value="matrix">双窗配准矩阵 NPY</option>' : ""}
    </select></label>
    <p class="muted" id="formatHelp"></p>
    <div id="datasetSettings" hidden></div>
    <div id="simpleExport"><div class="row"><button id="exportHere" class="line">保存到本机</button>
    <button id="exportThere" class="primary">导出到服务器</button></div>
    ${window.chrome?.webview || document.body.dataset.nativeSave ? "" : '<button id="saveAs" class="line wide">标注 JSON 另存为…</button>'}</div>`);
  const choice = $("#exportKind");
  on("saveAs",()=>{close();return exportMarks(app,true);});
  choice.onchange = () => {
    const dataset=choice.value==="dataset", settings=$("#datasetSettings");
    $("#simpleExport").hidden=dataset;
    if ($("#saveAs")) $("#saveAs").hidden=choice.value!=="marks";
    settings.hidden=!dataset;
    if (dataset && !settings.childElementCount) datasetSettings(app,settings,choice);
    $("#formatHelp").hidden=dataset;
    $("#formatHelp").textContent = ({
    marks:"保留类别、几何形状、描述和测量。需要继续编辑时选 JSON。",
    contour_info:"每个矩形或多边形生成一个区域，保留类别和颜色，忽略测量线。在图层中打开。",
    nucleus_info:"每个多边形会被当作一个细胞核并计算质心。仅当所有多边形都逐核描绘时使用。忽略矩形和测量线，不会自动分割。",
    edited:"保存分析图层中的细胞核及改类结果。",
    view:"保存当前显示的玻片和叠加标注。",
    tasks:"导出切片库的任务进度。",
    matrix:"保存当前双窗的配准矩阵。"
  })[choice.value] || "";
  };
  choice.onchange();
  async function run(remote) {
    const kind = choice.value;
    close();
    if (kind==="marks") return exportMarks(app,false,remote);
    if (kind==="edited") return p.results.exportNuclei(p,remote);
    const save = (name,value) => remote ? remoteSave(app,name,value) : download(name,value);
    if (kind==="view") return p.capture(save);
    if (kind==="tasks") return save("slide_info.json",app.tasks);
    if (kind==="matrix") return save("registration.npy",await api("matrix",app.link,true));
    const bytes = await api("annotation-pkl",{...r.export(),kind},true);
    return save(base + (kind==="nucleus_info" ? "_nucleus.pkl" : "_regions.pkl"),bytes);
  }
  on("exportHere",()=>run(false));
  on("exportThere",()=>run(true));
}
export function fixed(app) {
  modal(
    "固定矩形尺寸",
    '<div class="row">宽 <input id="fw" type="number" min="1" value="' +
      app.fixed[0] +
      '"> 高 <input id="fh" type="number" min="1" value="' +
      app.fixed[1] +
      '"> px<div class="grow"></div>' +
      button("setFixed", "", "", "应用", "primary") +
      "</div>",
  );
  on("setFixed", () => {
    const v = [+$("#fw").value, +$("#fh").value];
    if (v.every((x) => x > 0 && Number.isSafeInteger(x))) {
      app.fixed = v;
      api("preferences", { fixed: v });
      close();
      app.refresh();
    }
  });
}
export function marks(app) {
  const p = app.active,
    r = p.rec,
    sel = r.selected;
  const cats = Object.keys(r.cats);
  const count = r.categoryCounts();
  const first = Math.max(0, Math.floor(Math.max(r.sel, 0) / 100) * 100);
  const rows = r.items.slice(first, first + 100);
  $("#panel").innerHTML =
    '<div class="block"><div class="row"><h3 class="grow">标注类别</h3>' +
    button("addCat", "plus", "新增类别") +
    "</div>" +
    cats
      .map(
        (k, i) =>
          '<div class="cat ' +
          (k === r.cat ? "active" : "") +
          '" data-cat="' +
          i +
          '"><span class="dot" style="background:' +
          hex(r.cats[k]) +
          '"></span><span class="grow cut">' +
          esc(k) +
          "</span>" +
          button("edit" + i, "pencil", "编辑类别") +
          "<small>" +
          (count.get(k) || 0) +
          "</small></div>",
      )
      .join("") +
    (p.tool === 1
      ? '<div class="row">' +
        button(
          "fixed",
          "settings-2",
          "调整固定框",
          "尺寸 " + app.fixed.join(" × ") + " px",
          "line wide",
        ) +
        "</div>"
      : "") +
    '</div><div class="block"><div class="row"><h3>标注列表</h3><span class="tag">' +
    r.items.length +
    '</span><div class="grow"></div>' +
    button("visible", p.hidden ? "eye-off" : "eye", "显示 / 隐藏") +
    button("clear", "trash-2", "清空标注") +
    "</div>" +
    (r.items.length > 100
      ? '<div class="row">' +
        button("priorPage", "chevron-left", "上一页") +
        '<small class="grow">第 ' +
        (first + 1) +
        "–" +
        (first + rows.length) +
        " 项</small>" +
        button("nextPage", "chevron-right", "下一页") +
        "</div>"
      : "") +
    (r.items.length
      ? '<div class="row">' +
        button("prev", "chevron-left", "上一个") +
        '<small class="grow">' +
        (r.sel < 0
          ? "选择标注以复核"
          : "复核 " + (r.sel + 1) + " / " + r.items.length) +
        "</small>" +
        button("next", "chevron-right", "下一个") +
        "</div>"
      : "") +
    (sel
      ? '<div class="row"><select id="classify" class="grow">' +
        cats
          .map(
            (k, i) =>
              '<option value="' +
              i +
              '" ' +
              (sel.type === k ? "selected" : "") +
              ">" +
              esc(k) +
              "</option>",
          )
          .join("") +
        "</select>" +
        button("note", "pencil", "描述") +
        button("delete", "trash-2", "删除选中项") +
        "</div>"
      : "") +
    rows
      .map(
        (a, j) =>
          '<div class="item ' +
          (first + j === r.sel ? "active" : "") +
          '" data-item="' +
          (first + j) +
          '"><span class="dot" style="background:' +
          hex(a.color) +
          '"></span><span class="grow cut">标注' +
          (first + j) +
          " · " +
          esc(a.type) +
          "<br><small>" +
          esc(a.description || a.tool) +
          "</small></span><small>" +
          (a.distance ? Number(a.distance).toFixed(1) + " μm" : "") +
          "</small>" +
          icon("locate-fixed") +
          "</div>",
      )
      .join("") +
    (r.items.length
      ? ""
      : '<div class="empty">' +
        icon("square-dashed") +
        "<strong>暂无标注</strong><small>选择左侧工具，在切片上绘制区域</small></div>") +
    '</div><div class="bottom"><div class="row">' +
    button("import","upload","","导入标注","line grow") +
    button("exportOptions","download","","导出标注","line grow") + "</div></div>";
  on("import",()=>labelFile(app,(doc,review)=>importDocument(app,p,doc,review)));
  on("exportOptions",()=>exportOptions(app));
  all("[data-cat]").forEach((el, i) => {
    el.oncontextmenu = (e) => {
      e.preventDefault();
      popup(e, [
        ["修改标注", () => category(app, r, cats[i])],
        [
          "修改颜色",
          () => {
            category(app, r, cats[i]);
            $("#color").focus();
          },
        ],
        [
          "删除",
          () => {
            category(app, r, cats[i]);
            if (confirm("删除此类别？")) $("#removeCat").click();
          },
        ],
      ]);
    };
    el.onclick = () => {
      p.draw.cancel();
      r.cat = cats[i];
      app.refresh();
    };
    on("edit" + i, (e) => {
      e.stopPropagation();
      category(app, r, cats[i]);
    });
  });
  all("[data-item]").forEach((el) => {
    el.onclick = () => locate(app, +el.dataset.item);
    el.oncontextmenu = (e) => {
      e.preventDefault();
      locate(app, +el.dataset.item);
      popup(e, [
        ["修改标注", () => $("#classify").focus()],
        ["修改描述", () => $("#note").click()],
        ["删除标注", () => remove(r)],
      ]);
    };
  });
  on("priorPage", () => locate(app, first - 100));
  on("nextPage", () => locate(app, first + 100));
  on("addCat", () => category(app, r));
  on("visible", () => {
    p.draw.cancel();
    p.hidden = !p.hidden;
    app.refresh();
  });
  on("fixed", () => fixed(app));
  on("clear", () => {
    if (r.items.length && confirm("清空这张切片的标注？")) {
      p.draw.cancel();
      r.replaceItems(() => {
        r.data.items = [];
        r.sel = -1;
      });
    }
  });
  on("delete", () => remove(r));
  on("prev", () => locate(app, r.sel - 1));
  on("next", () =>
    r.sel === r.items.length - 1 ? exportMarks(app) : locate(app, r.sel + 1),
  );
  on("note", () => {
    const v = prompt("标注描述", sel.description || "");
    if (v !== null) r.replaceItems(() => {
      r.items[r.sel] = { ...sel, description: v };
    });
  });
  if (sel)
    $("#classify").onchange = (e) =>
      r.replaceItems(() => {
        r.items[r.sel] = { ...sel, type: cats[+e.target.value] };
      });
}
export function info(app) {
  const p = app.active,
    m = p.meta,
    r = p.rec;
  const options = {
    rgb: "原始 RGB",
    h: "苏木精 Hematoxylin",
    e: "伊红 Eosin",
    dab: "DAB",
    norm: "HE 染色标准化",
  };
  $("#panel").innerHTML =
    '<div class="block"><h3>图像显示与染色</h3>' +
    (m.channels
      ? p.gains
          .map(
            (v, i) =>
              '<label class="field">通道 ' +
              (i + 1) +
              '<input type="range" style="width:54%" data-ch="' +
              i +
              '" min="0" max="10" step=".1" value="' +
              v +
              '"><span>' +
              v +
              "</span></label>",
          )
          .join("")
      : '<select class="wide" id="mode" style="margin-top:14px">' +
        Object.entries(options)
          .map(
            ([k, v]) =>
              '<option value="' +
              k +
              '" ' +
              (k === p.mode ? "selected" : "") +
              ">" +
              v +
              "</option>",
          )
          .join("") +
        "</select>") +
    (m.channels ? "" : '<p class="muted">除原始 RGB 外均为软件按颜色计算的预览，不修改原片。苏木精估算蓝紫色成分，伊红估算粉红色成分，DAB 估算棕色成分，仅适合对应染色。HE 标准化用于减少色差。</p>') +
    '</div><div class="block"><h3>切片信息</h3>' +
    field("文件", m.name) +
    '<div class="field"><span class="muted">染色类型</span><strong id="stainHint">识别中…</strong></div>' +
    '<small id="stainNote"></small>' +
    field("读取器", m.vendor) +
    field("大小", size(m.size)) +
    field("尺寸", m.width + " × " + m.height) +
    (m.sample ? '<p class="muted">随包提供的 OpenSlide 公开示例，供练习阅片和标注。</p>' : "") +
    field("文件物镜", m.power ? m.power + "×" : "未记录") +
    field("文件 MPP", formatMPP(m.mpp)) +
    (equivalentPower(r.mpp) ? field("MPP 折算", "≈" + Number(equivalentPower(r.mpp).toFixed(2)) + "×") : "") +
    '<small>按 0.25 µm/px 对应 40× 估算。优先使用文件物镜倍率。双值按 X / Y 排列。</small>' +
    '</div><div class="block" id="sourceLevels"><h3>文件原生层级 · ' + m.levels + ' 层</h3>' +
    (m.pyramid || []).map(({width,height,downsample,power},i) => {
      const mag = power ? power + "×" : p.power ? (m.power && i === 0 ? "" : "≈") + Number((p.power/downsample).toPrecision(4)) + "×" : "倍率未知";
      return '<div class="levelRow"><strong>L' + i + '　' + mag + '</strong><span>' +
        formatMPP(r.mpp,downsample) + '</span><small>' + width.toLocaleString("en-US") + ' × ' +
        height.toLocaleString("en-US") + ' px · ' + (i ? Number(downsample.toPrecision(5)) + ' 倍下采样' : '原图') + '</small></div>';
    }).join("") +
    '<small>L0 是原始分辨率。低倍率层通常由原图缩小生成。列表不含浏览时临时生成的缩放层。超过原图倍率后只放大已有像素。</small>' +
    '</div><div class="block"><h3>像素校准</h3><small>单位 μm/px · 修改后重新计算测量长度</small><div class="row" style="margin:12px 0">' +
    ["X", "Y"]
      .map(
        (k, i) =>
          k +
          ' <input type="number" id="m' +
          i +
          '" value="' +
          (r.mpp[i] || "") +
          '" step=".001" min=".0001">',
      )
      .join(" ") +
    "</div>" +
    button("calibrate", "check", "", "应用校准", "line wide") +
    "</div>";
  const label=$("#stainHint"),note=$("#stainNote"),revision=p.overviewRevision;
  if (!p.stainRequest || p.stainRevision!==revision) {
    p.stainRevision=revision;
    p.stainRequest=api("stain/"+m.id).catch(()=>{
      p.stainRequest=null;
      return {label:"无法确定",source:"读取失败"};
    });
  }
  p.stainRequest.then(result=>{
    if (!label.isConnected) return;
    label.textContent=result.label+"（"+result.source+"）";
    if(result.source==="图像推测")note.textContent="根据原始 RGB 概览估计，请核对染色记录。";
  });
  if ($("#mode")) $("#mode").onchange = (e) => p.load(e.target.value);
  all("[data-ch]").forEach((b, i) => {
    b.oninput = () => (b.nextElementSibling.textContent = b.value);
    b.onchange = () => {
      p.gains[i] = +b.value;
      p.load(p.gains.join(","));
    };
  });
  on("calibrate", () => {
    const v = [+$("#m0").value, +$("#m1").value];
    if (!v.every((a) => Number.isFinite(a) && a > 0))
      return toast("请输入有效的像素尺寸");
    r.replaceItems(() => {
      r.data.mpp = v;
      r.items.forEach((a, i) => {
        if (a.tool === tools[4]) r.items[i] = { ...a, distance: undefined };
      });
    });
  });
}
