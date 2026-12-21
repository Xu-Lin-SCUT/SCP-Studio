import { $, api, modal, close, esc, button, toast } from "./ui.js";


export function remoteSave(app, name, value, done) {
  return remoteBrowser(app, "export", done, {name, value});
}
export function sampleIndex(note,spec,name) {
  if(spec.count===1)return 0;
  const preferred=Number(name.match(/^PanNuke-(\d+)-/)?.[1] || 0);
  note.innerHTML='<label>PanNuke '+(spec.channels===3?"图像":"掩膜")+'序号（0 – '+(spec.count-1)+'）<input type="number" id="sampleIndex" min="0" max="'+(spec.count-1)+'" required></label><button id="sampleGo" class="primary">继续导入</button>';
  const input=$("#sampleIndex"),dialog=$("dialog");
  input.value=preferred<spec.count?preferred:0;
  input.select();
  return new Promise(resolve=>{
    const cancel=()=>resolve(null);
    dialog.addEventListener("close",cancel,{once:true});
    $("#sampleGo").onclick=()=>{
      if(!input.reportValidity())return;
      dialog.removeEventListener("close",cancel);
      note.textContent="正在读取图块…";
      resolve(input.valueAsNumber);
    };
    input.onkeydown=e=>{if(e.key==="Enter"){e.preventDefault();$("#sampleGo").click();}};
  });
}

export async function remoteBrowser(app, kind = null, consume = null, output = null, optionsForFile = null) {
  const types = {array:[".npy"],labels:[".pkl",".pickle",".npy",".mat",".xml",".geojson",".json",".csv",".png"],marks:[".json"],results:[".json",".pkl",".pickle"],matrix:[".npy"],tasks:[".json"]};
  const labels = {array:"PanNuke 图像",labels:"标注",marks:"标注 JSON",results:"分析结果 JSON / PKL",matrix:"配准矩阵 NPY",tasks:"任务表 JSON"};
  modal(output ? "导出到服务器" : kind ? "SSH 导入 · " + labels[kind] : "SSH 远程阅片", `
    <label>服务器<input id="alias" list="hosts" class="wide" placeholder="选择已有 SSH 别名或输入主机名"><datalist id="hosts"></datalist></label>
    <p class="muted">${output ? "请选择有写入权限的目录。只上传选定的导出文件，最大 128 MiB。" : "使用已有 OpenSSH 密钥连接。按服务器分别记住阅片和导入目录，单层大图的清晰概览缓存在本机（最多 128 MiB）。"}</p>
    <label><input type="checkbox" id="filesOnly"> 仅使用 SFTP（不在服务器执行命令）</label>
    <label>${output ? "保存目录" : "目录或文件（可选）"}<input class="wide" id="remotePath" placeholder="留空从自己的主目录开始"></label>
    ${output ? '<label>文件名<input class="wide" id="remoteName"></label>' : ""}
    <div class="row" style="margin-top:14px">
      ${button("listSSH","folder-open","","浏览目录","primary")}
      ${!kind?button("computeSettings","","","计算服务器","line"):""}
      ${button("fileSSH","","",output ? "保存到此目录" : "直接打开文件","line")}
    </div>
    ${!kind && app.main ? '<p><label><input type="checkbox" id="asPair"> 作为双窗副图打开</label></p>' : ""}
    <p id="notice" role="status">自动使用已有解码环境，无法运行 Python 时改用 SFTP。普通图片可能传输完整文件。特殊格式需要临时副本时会先征求同意。</p>
    <input id="filterSSH" class="wide" placeholder="筛选当前目录" hidden><div id="sshPages" hidden></div><div id="entries"></div>`);
  const alias = $("#alias"), target = $("#remotePath"), note = $("#notice"),
    list = $("#entries"), pair = $("#asPair");
  if (kind && !output) note.textContent = "只读导入 " + labels[kind] + "，不会修改远程文件。请确认结果与当前切片对应。";
  const filename = $("#remoteName");
  if (output) {
    note.textContent = "通过 SFTP 另存为新文件，同名文件不会覆盖。请确认目录可写。";
    filename.value = output.name;
  }
  alias.disabled = target.disabled = $("#listSSH").disabled = $("#fileSSH").disabled = true;
  const options = await api("ssh/options",{kind,slideId:app.active?.meta.id});
  if (!alias.isConnected) return;
  if(kind)alias.disabled = target.disabled = $("#listSSH").disabled = $("#fileSSH").disabled = false;
  for (const name of options.hosts) $("#hosts").append(new Option(name,name));
  if(!kind){
    const profiles=await api("compute",{host:"localhost",action:"profiles"});
    if(!alias.isConnected)return;
    for(const name of profiles)if(!options.hosts.includes(name))$("#hosts").append(new Option(name,name));
    $("#computeSettings").onclick=async()=>{
      const {computeDialog}=await import("./compute.js");
      computeDialog(alias.value.trim(),null,null,async host=>{
        await remoteBrowser(app);
        $("#alias").value=host;
        $("#alias").dispatchEvent(new Event("input"));
      });
    };
  }
  const filesOnly = $("#filesOnly");
  const saved=options.locations,slides=options.slides;
  const slideHost=slides[0]?.host;
  const preferred=kind && options.active ? options.active : saved[0]?.host || slideHost;
  function restore(account){
    const own=saved.find(r=>r.host===account);
    const slide=slides.find(r=>r.host===account);
    target.value=own?.path || (!output && slide?.path) || "";
    filesOnly.checked=!!(output || (own || slide)?.sftpOnly);
  }
  if (output) filesOnly.parentElement.hidden = true;
  const pages = $("#sshPages"), search = $("#filterSSH");
  function resetRows() {
    pages.hidden = search.hidden = true;
    pages.replaceChildren();
    list.replaceChildren();
    search.oninput = null;
  }
  filesOnly.onchange = resetRows;
  alias.oninput = () => {restore(alias.value.trim()); resetRows();};
  alias.value = preferred || (options.hosts.length===1?options.hosts[0]:"");
  restore(alias.value);
  alias.disabled = target.disabled = $("#listSSH").disabled = $("#fileSSH").disabled = false;
  if (output) target.placeholder = "点浏览目录从主目录开始，或填写绝对路径";
  async function request(file, value = target.value.trim()) {
    if (alias.disabled) return;
    const account = alias.value.trim();
    if (output && file && !value) {
      note.textContent = "请先浏览目录或填写可写目录的绝对路径";
      return;
    }
    if (!account || ((file || value) && !value.startsWith("/"))) {
      note.textContent = "请填写别名和以 / 开头的路径";
      return;
    }
    const buttons = [alias,target,filesOnly,filename,$("#listSSH"),$("#fileSSH"),pair].filter(Boolean);
    buttons.forEach(b => b.disabled = true);
    target.value = value;
    note.textContent = file ? "正在读取文件，大图首次打开可能需要一些时间…" : "正在连接…";
    resetRows();
    try {
      if (file && output) {
        const name = filename.value.trim();
        if (!name || name.startsWith(".") || /[\\/]/.test(name) ||
            !name.toLowerCase().endsWith(output.name.slice(output.name.lastIndexOf("."))))
          throw Error("请保留原扩展名，文件名不能含路径");
        const dest = value.replace(/\/+$/, "") + "/" + name;
        if (!confirm("保存到 " + account + "\n" + dest + "\n仅新建文件，不覆盖已有文件。")) {
          note.textContent = "已取消，未写入服务器";
          return;
        }
        note.textContent = "正在上传，请等待服务器确认…";
        const bytes = output.value instanceof Blob ? await output.value.arrayBuffer() :
          new TextEncoder().encode(JSON.stringify(output.value,null,2)).buffer;
        const saved = await api("ssh/export?" + new URLSearchParams({host:account,path:dest}),bytes);
        if (!saved.saved) throw Error("服务器未确认保存");
        if (note.isConnected) close();
        toast("已保存到 " + account + " · " + saved.path);
        consume?.();
        return;
      }
      const binary = file && ["results","labels"].includes(kind) && /\.p(kl|ickle)$/i.test(value);
      if (binary && !confirm("PKL 存在反序列化风险。确认这是可信来源且与当前切片对应的结果吗？")) {
        note.textContent = "已取消导入";
        return;
      }
      const params={host:account,sftpOnly:filesOnly.checked,path:value,kind,trusted:binary,options:optionsForFile};
      if(file && kind==="labels" && /\.npy$/i.test(value)){
        const {payload}=await api("ssh/import",{...params,kind:"arrayInfo"});
        if(!note.isConnected || !$("dialog").open)return;
        const index=await sampleIndex(note,payload,optionsForFile.name);
        if(index===null || !note.isConnected || !$("dialog").open)return;
        params.options={...optionsForFile,index};
        if(payload.channels===3)params.kind="array";
      }
      let result = await api("ssh/" + (file ? (kind ? "import" : "open") : "list"),params);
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
      if (!file) value = target.value = result.path;
      if (file) {
        if (kind) await consume(result.payload,params.kind==="array");
        else await app.open(result.id, !!pair?.checked);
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
        if (result.entry) {
          const open=document.createElement("button");
          open.className="primary wide";
          open.textContent="打开配套玻片 " + result.entry.split("/").pop();
          open.onclick=()=>request(true,result.entry);
          list.append(open);
        }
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
    if (e.key === "Enter" && !e.isComposing) request(!output && (types[kind] || options.extensions).some(ext => target.value.trim().toLowerCase().endsWith(ext)));
  };
  $("#listSSH").onclick = () => request(false);
  $("#fileSSH").onclick = () => request(true);
}
