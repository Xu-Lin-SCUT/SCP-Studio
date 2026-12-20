// Exercise real result endpoints. Only the Windows path picker is substituted.
const { chromium } = require("playwright-core");
const { spawn, execFileSync } = require("node:child_process");
const assert = require("node:assert/strict");
const python = "runtime/python.exe";
const data = {
  properties: {
    nucleus_info: { A:{type:1,color:[255,0,0]}, B:{type:2,color:[0,255,0]} },
    nucleus_diff_info: { FP:{color:[255,0,255]} },
    contour_info: { ROI:{type:1,color:[0,0,255]} },
    heatmap_info: { downsample:1100 }
  },
  nucleus_info: { center:[[1110,1483]], type:[1],
    contour:[[[1060,1433],[1160,1433],[1160,1533],[1060,1533]]] },
  nucleus_diff_info:{center:[[850,1300]],diff_array:["FP"]},
  contour_info:{type:[1],contour:[[[900,850],[1150,900],[1400,1000]]]},
  heatmap_info:{Heat:[[1,.2],[.5,1]], Other:[[.2,.4],[1,.5]]}
};
const setup = `
import server, tempfile, json, pickle, sys, scp.data
from pathlib import Path
with tempfile.TemporaryDirectory() as tmp:
    root=Path(tmp)
    scp.data.DB=root/'test.sqlite3'
    sample=root/'CMU-1-Small-Region.pkl'
    raw=json.loads(sys.argv[1])
    sample.write_bytes(pickle.dumps(raw))
    manual=root/'manual.pkl'
    raw['heatmap_info']={'Manual':[[1,.3],[.1,0]]}
    manual.write_bytes(pickle.dumps(raw))
    server.browse=lambda kind: str(root if kind=='folder' else manual)
    server.remote_paths['remote-test']=(None,'/cases/CMU-1-Small-Region.svs')
    with server.Server(('127.0.0.1',0),server.Handler) as http:
        print('http://127.0.0.1:'+str(http.server_port)+'/',flush=True)
        http.serve_forever()
`;
(async()=>{
  const child=spawn(python,["-c",setup,JSON.stringify(data)],{windowsHide:true,stdio:["ignore","pipe","inherit"]});
  let browser;
  try {
    const url=await new Promise((resolve,reject)=>{
      child.stdout.once("data",b=>resolve(b.toString().trim()));
      child.once("exit",()=>reject(Error("test server failed")));
    });
    browser=await chromium.launch({channel:"msedge",headless:true});
    const p=await browser.newPage({viewport:{width:1280,height:810}});
    const errors=[];
    p.on("pageerror",e=>errors.push(e.message));
    p.on("dialog",d=>d.accept());
    p.setDefaultTimeout(8000);
    await p.goto(url);
    await p.waitForSelector(".pane[data-loaded=rgb]");
    await p.click("[data-tab=layers]");
    const pixels=async()=>{
      await p.evaluate(()=>new Promise(r=>requestAnimationFrame(()=>requestAnimationFrame(()=>r()))));
      return p.locator("canvas.draw").evaluate(c=>{
        const a=c.getContext("2d").getImageData(0,0,c.width,c.height).data;
        let sum=0;
        for(let i=3;i<a.length;i+=4)sum+=a[i];
        return sum;
      });
    };
    const range=(sel,value)=>p.locator(sel).evaluate((el,v)=>{
      el.value=v; el.dispatchEvent(new Event("input",{bubbles:true}));
    },value);
    await p.check("#grid");
    const a=await pixels(); assert(a>0);
    await p.fill("#gsize","200"); const b=await pixels(); assert.notEqual(a,b);
    await p.fill("#gstride","256"); const c=await pixels(); assert.notEqual(b,c);
    await range("#galpha",0); assert.equal(await pixels(),0);
    await p.uncheck("#grid");
    console.log("PASS grid size, stride and opacity");
    const chooser=p.waitForEvent("filechooser");
    await p.click("#json");
    await (await chooser).setFiles({name:"results.json",mimeType:"application/json",buffer:Buffer.from(JSON.stringify(data))});
    await p.waitForSelector("#nexport");
    assert.equal(await p.locator("[data-layer]").count(),6);
    const heat=await pixels();
    await range("#alpha",0); assert((await pixels())<heat);
    await p.check("[data-layer='5']");
    assert(!await p.isChecked("[data-layer='4']"));
    for(const i of [0,2,3]){
      const before=await pixels();
      await p.uncheck("[data-layer='"+i+"']");
      assert((await pixels())<before);
      await p.check("[data-layer='"+i+"']");
    }
    console.log("PASS JSON heatmap, nuclei, region, difference and visibility");
    await p.click("#pkl");
    await p.getByText("Manual",{exact:true}).waitFor();
    await Promise.all([
      p.waitForResponse(r=>r.url().endsWith("/api/result-folder") && r.ok()),
      p.click("#resultDir")
    ]);
    await p.click("#autoResult");
    await p.getByText("Heat",{exact:true}).waitFor();
    const remote=await p.evaluate(async()=> (await fetch("/api/paired-result",{method:"POST",headers:{"X-SCP":"1"},body:JSON.stringify({id:"remote-test"})})).json());
    assert.deepEqual(remote,data);
    console.log("PASS manual PKL and matching local / simulated SSH names");
    const box=await p.locator(".pane").boundingBox();
    await p.mouse.dblclick(box.x+box.width/2,box.y+box.height/2);
    await p.click('[data-n="1"]');
    const counts=()=>p.locator("[data-layer] + span + small").evaluateAll(els=>els.slice(0,2).map(el=>el.textContent));
    assert.deepEqual(await counts(),["细胞核 0","细胞核 1"]);
    await p.keyboard.press("Control+z");
    assert.deepEqual(await counts(),["细胞核 1","细胞核 0"]);
    await p.keyboard.press("Control+y");
    assert.deepEqual(await counts(),["细胞核 0","细胞核 1"]);
    const dl=p.waitForEvent("download");
    await p.click("#nexport");
    const file=await (await dl).path();
    const decoded=JSON.parse(execFileSync(python,["-c",`
import sys,json
from scp.data import LegacyResults,jsonable
with open(sys.argv[1],'rb') as f:print(json.dumps(LegacyResults(f).load(),default=jsonable))
`,file],{windowsHide:true,encoding:"utf8"}));
    assert.deepEqual(decoded.nucleus_info.type,[-2]);
    assert.deepEqual(decoded.nucleus_info.contour,data.nucleus_info.contour);
    assert.equal(decoded.properties.nucleus_info.B.number,1);
    assert.deepEqual(errors,[]);
    console.log("PASS double-click reclassification, PKL export and reread");
  } finally {
    if(browser)await browser.close();
    child.kill();
  }
})().catch(e=>{ console.error(e); process.exitCode=1; });
