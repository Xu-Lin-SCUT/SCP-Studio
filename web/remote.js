import { $, api, modal, close, esc, button } from "./ui.js";

let host = "", path = "";
export async function remoteBrowser(app) {
  modal("SSH 远程阅片", `
    <label>服务器<input id="alias" list="hosts" class="wide" placeholder="选择已有 SSH 别名或输入主机名"><datalist id="hosts"></datalist></label>
    <p class="muted">使用已有 OpenSSH 密钥连接。打开后在本机记住上次使用的服务器和目录。</p>
    <label>目录或文件（可选）<input class="wide" id="remotePath" placeholder="留空从自己的主目录开始"></label>
    <div class="row" style="margin-top:14px">
      ${button("listSSH","folder-open","","浏览目录","primary")}
      ${button("fileSSH","","","直接打开文件","line")}
    </div>
    ${app.main ? '<p><label><input type="checkbox" id="asPair"> 作为双窗副图打开</label></p>' : ""}
    <p id="notice" role="status">平铺彩色 SVS、TIFF 金字塔按需读取。JPG、PNG、BMP、WebP 和普通 TIFF 在本机解码，可能需要传完整张图片。</p>
    <input id="filterSSH" class="wide" placeholder="筛选当前目录" hidden><div id="entries"></div>`);
  const alias = $("#alias"), target = $("#remotePath"), note = $("#notice"),
    list = $("#entries"), pair = $("#asPair");
  alias.disabled = target.disabled = $("#listSSH").disabled = $("#fileSSH").disabled = true;
  const options = await api("ssh/options",{});
  if (!alias.isConnected) return;
  alias.disabled = target.disabled = $("#listSSH").disabled = $("#fileSSH").disabled = false;
  for (const name of options.hosts) $("#hosts").append(new Option(name,name));
  host ||= options.last?.host || (options.hosts.length === 1 ? options.hosts[0] : "");
  path ||= options.last && options.last.host === host ? options.last.path : "";
  alias.oninput = () => {target.value = ""; list.replaceChildren();};
  alias.value = host;
  target.value = path;
  async function request(file, value = target.value.trim()) {
    if (alias.disabled) return;
    const account = alias.value.trim();
    if (!account || ((file || value) && !value.startsWith("/"))) {
      note.textContent = "请填写别名和以 / 开头的路径";
      return;
    }
    const buttons = [alias,target,$("#listSSH"),$("#fileSSH"),pair].filter(Boolean);
    buttons.forEach(b => b.disabled = true);
    target.value = value;
    note.textContent = file ? "正在读取文件，大图首次打开可能需要一些时间…" : "正在连接…";
    $("#filterSSH").hidden = true;
    list.replaceChildren();
    try {
      const result = await api("ssh/" + (file ? "open" : "list"), {host:account,path:value});
      if (!note.isConnected || !$("dialog").open) return;
      host = account;
      if (!file) value = target.value = result.path;
      path = file ? value.slice(0,value.lastIndexOf("/")) || "/" : value;
      if (file) {
        await app.open(result.id, !!pair?.checked);
        if (note.isConnected) close();
        return;
      }
      note.textContent = result.rows.length + " 项 · 点击目录进入，点击文件打开";
      const base = value.replace(/\/+$/, "");
      const search = $("#filterSSH");
      search.hidden = false;
      search.value = "";
      search.oninput = () => {
        for (const item of list.children)
          item.hidden = item.dataset.name !== ".." && !item.dataset.name.includes(search.value.toLowerCase());
      };
      result.rows.sort(([a,d],[b,e]) => e-d || a.localeCompare(b, "zh", {numeric:true}));
      if (base) result.rows.unshift(["..",true]);
      for (const [name,dir] of result.rows) {
        const b = document.createElement("button");
        b.className = "wide";
        b.dataset.name = name.toLowerCase();
        b.textContent = (dir ? "▸  " : "　  ") + name;
        b.onclick = () => request(!dir,name === ".." ?
          base.slice(0,base.lastIndexOf("/")) || "/" : base + "/" + name);
        list.append(b);
      }
    } catch (e) {
      note.textContent = e.message;
    } finally {
      buttons.forEach(b => b.disabled = false);
    }
  }
  target.onkeydown = alias.onkeydown = e => {
    if (e.key === "Enter" && !e.isComposing) request(/\.(svs|tiff?|bif|jpe?g|png|bmp|webp)$/i.test(target.value.trim()));
  };
  $("#listSSH").onclick = () => request(false);
  $("#fileSSH").onclick = () => request(true);
}
