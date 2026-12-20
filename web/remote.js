import { $, api, modal, close, esc, button } from "./ui.js";

let host = "", path = "";
export async function remoteBrowser(app) {
  modal("SSH 远程阅片", `
    <label>服务器<input id="alias" list="hosts" class="wide" placeholder="选择已有 SSH 别名或输入主机名"><datalist id="hosts"></datalist></label>
    <p class="muted">使用已有 OpenSSH 密钥连接。本机记住服务器和目录，单层大图的清晰概览缓存在本机（最多 128 MiB）。</p>
    <label><input type="checkbox" id="filesOnly"> 仅使用 SFTP（不在服务器执行命令）</label>
    <label>目录或文件（可选）<input class="wide" id="remotePath" placeholder="留空从自己的主目录开始"></label>
    <div class="row" style="margin-top:14px">
      ${button("listSSH","folder-open","","浏览目录","primary")}
      ${button("fileSSH","","","直接打开文件","line")}
    </div>
    ${app.main ? '<p><label><input type="checkbox" id="asPair"> 作为双窗副图打开</label></p>' : ""}
    <p id="notice" role="status">自动使用已有解码环境，无法运行 Python 时改用 SFTP。普通图片可能传输完整文件。特殊格式需要临时副本时会先征求同意。</p>
    <input id="filterSSH" class="wide" placeholder="筛选当前目录" hidden><div id="sshPages" hidden></div><div id="entries"></div>`);
  const alias = $("#alias"), target = $("#remotePath"), note = $("#notice"),
    list = $("#entries"), pair = $("#asPair");
  alias.disabled = target.disabled = $("#listSSH").disabled = $("#fileSSH").disabled = true;
  const options = await api("ssh/options",{});
  if (!alias.isConnected) return;
  alias.disabled = target.disabled = $("#listSSH").disabled = $("#fileSSH").disabled = false;
  for (const name of options.hosts) $("#hosts").append(new Option(name,name));
  host ||= options.last?.host || (options.hosts.length === 1 ? options.hosts[0] : "");
  path ||= options.last && options.last.host === host ? options.last.path : "";
  const filesOnly = $("#filesOnly");
  filesOnly.checked = options.last?.host === host && !!options.last?.sftpOnly;
  const pages = $("#sshPages"), search = $("#filterSSH");
  function resetRows() {
    pages.hidden = search.hidden = true;
    pages.replaceChildren();
    list.replaceChildren();
    search.oninput = null;
  }
  filesOnly.onchange = resetRows;
  alias.oninput = () => {target.value = ""; resetRows();};
  alias.value = host;
  target.value = path;
  async function request(file, value = target.value.trim()) {
    if (alias.disabled) return;
    const account = alias.value.trim();
    if (!account || ((file || value) && !value.startsWith("/"))) {
      note.textContent = "请填写别名和以 / 开头的路径";
      return;
    }
    const buttons = [alias,target,filesOnly,$("#listSSH"),$("#fileSSH"),pair].filter(Boolean);
    buttons.forEach(b => b.disabled = true);
    target.value = value;
    note.textContent = file ? "正在读取文件，大图首次打开可能需要一些时间…" : "正在连接…";
    resetRows();
    try {
      let result = await api("ssh/" + (file ? "open" : "list"), {host:account,sftpOnly:filesOnly.checked,path:value});
      if (!note.isConnected || !$("dialog").open) return;
      if (file && result.question) {
        if (!confirm(result.question)) {
          note.textContent = "已取消本机临时读取";
          return;
        }
        note.textContent = "正在临时读取文件，请稍候…";
        result = await api("ssh/open",{host:account,sftpOnly:filesOnly.checked,path:value,copySize:result.copySize});
        if (!note.isConnected || !$("dialog").open) return;
        if (result.question) throw Error("文件已变化，请重新选择");
      }
      host = account;
      if (!file) value = target.value = result.path;
      path = file ? value.slice(0,value.lastIndexOf("/")) || "/" : value;
      if (file) {
        await app.open(result.id, !!pair?.checked);
        if (note.isConnected) close();
        return;
      }
      const base = value.replace(/\/+$/, "");
      const compare = new Intl.Collator("zh", {numeric:true}).compare;
      const rows = result.rows.sort(([a,d],[b,e]) => e-d || compare(a,b));
      const pageSize = 100;
      let matches = rows, page = 0;
      search.hidden = false;
      search.value = "";
      search.placeholder = "筛选整个目录中的 " + rows.length + " 项";
      pages.innerHTML = '<button id="sshPrev">上一页</button><span></span><button id="sshNext">下一页</button>';
      const prev = $("#sshPrev"), next = $("#sshNext");
      function render() {
        const count = Math.ceil(matches.length/pageSize);
        pages.hidden = count <= 1;
        prev.disabled = page === 0;
        next.disabled = page + 1 >= count;
        $("span",pages).textContent = (page+1) + " / " + count;
        note.textContent = (result.sftpOnly ? "SFTP · " : "SSH · ") +
          (matches === rows ? "" : "匹配 " + matches.length + " 项 · ") + "共 " + rows.length + " 项";
        const start = page*pageSize;
        const visible = matches.slice(start,start+pageSize);
        if (base) visible.unshift(["..",true]);
        list.replaceChildren();
        for (const [name,dir] of visible) {
          const b = document.createElement("button");
          b.className = "wide";
          b.dataset.name = name.toLowerCase();
          b.textContent = name === ".." ? "↑  上级目录" : (dir ? "▸  " : "　  ") + name;
          b.onclick = () => request(!dir,name === ".." ?
            base.slice(0,base.lastIndexOf("/")) || "/" : base + "/" + name);
          list.append(b);
        }
        list.scrollTop = 0;
      }
      prev.onclick = () => { page--; render(); };
      next.onclick = () => { page++; render(); };
      search.oninput = () => {
        const term = search.value.trim().toLowerCase();
        matches = term ? rows.filter(([name]) => name.toLowerCase().includes(term)) : rows;
        page = 0;
        render();
      };
      render();
      search.scrollIntoView({block:"nearest"});
    } catch (e) {
      note.textContent = e.message;
    } finally {
      buttons.forEach(b => b.disabled = false);
    }
  }
  target.onkeydown = alias.onkeydown = e => {
    if (e.key === "Enter" && !e.isComposing) request(options.extensions.some(ext => target.value.trim().toLowerCase().endsWith(ext)));
  };
  $("#listSSH").onclick = () => request(false);
  $("#fileSSH").onclick = () => request(true);
}
