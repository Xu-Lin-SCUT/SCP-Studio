import { $, api, modal, close, esc, button } from "./ui.js";

let host = "", path = "";
export function remoteBrowser(app) {
  modal("SSH 远程阅片", `
    <label>SSH 配置别名<input id="alias" class="wide" placeholder="例如 my-slides"></label>
    <p class="muted">使用 Windows OpenSSH 已验证的密钥连接。只读访问，请填写获授权的目录或文件。</p>
    <label>服务器绝对路径<input class="wide" id="remotePath" placeholder="/home/user/slides"></label>
    <div class="row" style="margin-top:14px">
      ${button("listSSH","folder-open","","浏览目录","primary")}
      ${button("fileSSH","","","直接打开文件","line")}
    </div>
    ${app.main ? '<p><label><input type="checkbox" id="asPair"> 作为双窗副图打开</label></p>' : ""}
    <p id="notice" role="status">支持 8 位彩色平铺 SVS、TIFF 金字塔。按需读取，本机解码。</p>
    <div id="entries"></div>`);
  const alias = $("#alias"), target = $("#remotePath"), note = $("#notice"),
    list = $("#entries"), pair = $("#asPair");
  alias.value = host;
  target.value = path;
  async function request(file, value = target.value.trim()) {
    const account = alias.value.trim();
    if (!account || !value.startsWith("/")) {
      note.textContent = "请填写别名和以 / 开头的路径";
      return;
    }
    const buttons = [alias,target,$("#listSSH"),$("#fileSSH"),pair].filter(Boolean);
    buttons.forEach(b => b.disabled = true);
    target.value = value;
    note.textContent = file ? "正在读取切片索引…" : "正在连接…";
    list.replaceChildren();
    try {
      const result = await api("ssh/" + (file ? "open" : "list"), {host:account,path:value});
      if (!note.isConnected || !$("dialog").open) return;
      host = account;
      path = file ? value.slice(0,value.lastIndexOf("/")) || "/" : value;
      if (file) {
        await app.open(result.id, !!pair?.checked);
        if (note.isConnected) close();
        return;
      }
      note.textContent = result.length + " 项 · 点击目录进入，点击切片打开";
      const base = value.replace(/\/+$/, "");
      if (base) result.unshift(["..",true]);
      for (const [name,dir] of result) {
        const b = document.createElement("button");
        b.className = "wide";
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
  $("#listSSH").onclick = () => request(false);
  $("#fileSSH").onclick = () => request(true);
}
