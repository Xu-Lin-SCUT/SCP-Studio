export const $ = (s, r = document) => r.querySelector(s);
export const all = (s, r = document) => [...r.querySelectorAll(s)];
export const icon = (name) =>
  '<svg class="ic"><use href="/icons.svg#' + name + '"/></svg>';
export const esc = (v) =>
  String(v).replace(/[&<>"']/g, (c) => "&#" + c.charCodeAt(0) + ";");
export const button = (id, name, title, txt = "", cls = "") =>
  '<button id="' +
  id +
  '" class="' +
  cls +
  (txt ? "" : " icon") +
  '" title="' +
  esc(title) +
  '">' +
  (name ? icon(name) : "") +
  esc(txt) +
  "</button>";
export const field = (a, b) =>
  '<div class="field"><span class="muted">' +
  esc(a) +
  "</span><span>" +
  esc(b) +
  "</span></div>";
export const size = (v) =>
  v > 1e9 ? (v / 1e9).toFixed(2) + " GB" : (v / 1e6).toFixed(2) + " MB";
export const hex = (c) =>
  "#" +
  c
    .slice(0, 3)
    .map((i) => Number(i).toString(16).padStart(2, "0"))
    .join("");
export const rgba = (s) => [
  ...s
    .slice(1)
    .match(/../g)
    .map((h) => parseInt(h, 16)),
  255,
];
export const stem = (s) =>
  s
    .split(/[\\/]/)
    .pop()
    .replace(/\.[^.]+$/, "");
export const on = (id, fn) => {
  const el = $("#" + id);
  if (el) el.onclick = fn;
};
export async function api(url, data, binary = false) {
  const res = await fetch(
    "/api/" + url,
    data === undefined
      ? {}
      : {
          method: "POST",
          headers: { "X-SCP": "1", ...(url==="trusted-result" ? {"X-SCP-Trusted":"1"} : {}) },
          body: data instanceof ArrayBuffer ? data : JSON.stringify(data),
        },
  );
  if (!res.ok) throw Error((await res.json()).error);
  return binary ? res.blob() : res.json();
}
let timer;
export function toast(t) {
  const el = $("#toast");
  el.textContent = t;
  el.hidden = false;
  clearTimeout(timer);
  timer = setTimeout(() => (el.hidden = true), 3900);
}
window.addEventListener("unhandledrejection", (e) =>
  toast(e.reason?.message || "操作失败"),
);
export function modal(title, body) {
  $("h2").textContent = title;
  $("article").innerHTML = body;
  if (!$("dialog").open) $("dialog").showModal();
}
export const close = () => $("dialog").close();
export function popup(e, items) {
  const p = $("#popup");
  p.innerHTML = items.map(([t]) => "<button>" + esc(t) + "</button>").join("");
  all("button", p).forEach(
    (b, i) =>
      (b.onclick = () => {
        p.hidden = true;
        items[i][1]();
      }),
  );
  p.hidden = false;
  p.style.left =
    Math.max(0, Math.min(e.clientX, innerWidth - p.offsetWidth - 8)) + "px";
  p.style.top =
    Math.max(0, Math.min(e.clientY, innerHeight - p.offsetHeight - 8)) + "px";
}
document.addEventListener("pointerdown", (e) => {
  if (!e.target.closest("#popup")) $("#popup").hidden = true;
});
export async function download(name, value, saveAs = false) {
  if (saveAs || document.body.dataset.nativeSave || window.chrome?.webview && new URLSearchParams(location.search).get("desktop")==="1") {
    const bytes = value instanceof Blob ? await value.arrayBuffer() :
      new TextEncoder().encode(JSON.stringify(value,null,2)).buffer;
    try {
      const cut=name.lastIndexOf(".");
      if(cut>0){
        let base=name.slice(0,cut).replace(/[<>:"/\\|?*\x00-\x1f]/g,"_");
        const encoder=new TextEncoder();
        base=Array.from(base).slice(0,220).join("");
        while(encoder.encode(base).length>220)base=Array.from(base).slice(0,-1).join("");
        name=base+name.slice(cut);
      }
      const result = await api("export?" + encodeURIComponent(name), bytes);
      toast(result.saved ? "已保存到 " + result.path : "已取消导出，草稿保留");
      return result.saved;
    } catch (e) {
      toast("导出失败，草稿保留 · " + e.message);
      return false;
    }
  }
  const url = URL.createObjectURL(
    value instanceof Blob
      ? value
      : new Blob([JSON.stringify(value, null, 2)], {
          type: "application/json",
        }),
  );
  const a = document.createElement("a");
  a.download = name;
  a.href = url;
  a.click();
  setTimeout(() => URL.revokeObjectURL(url), 60000);
  return true;
}
export function pick(accept, fn) {
  const f = document.createElement("input");
  f.type = "file";
  f.accept = accept;
  f.onchange = async () => {
    if (f.files[0]) await fn(f.files[0]);
  };
  f.click();
}
export function init() {
  all("[data-i]").forEach((b) => {
    if (!b.textContent) b.classList.add("icon");
    b.insertAdjacentHTML("afterbegin", icon(b.dataset.i));
  });
  on("close", close);
}

export function formatMPP(values, step = 1) {
  if (!values?.some(v => v > 0)) return "未知";
  const [x,y] = values.map(v => v > 0 ? String(Number((v*step).toPrecision(5))) : "—");
  return (x === y ? x : x + " / " + y) + " µm/px";
}
export function equivalentPower(values) {
  const [x,y] = values;
  if (!(x > 0 && y > 0) || Math.max(x,y)/Math.min(x,y) > 1.05) return null;
  return 10 / Math.sqrt(x*y);
}
