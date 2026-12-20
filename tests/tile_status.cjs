// Isolated browser regression for delayed/failed detail tiles and large SSH listings.
const { chromium } = require("playwright-core");
const { spawn } = require("node:child_process");
const assert = require("node:assert/strict");
(async () => {
  const child = spawn("runtime/python.exe", ["-u", "server.py", "--ui-check", "--port", "0"],
    {windowsHide:true,stdio:["ignore","pipe","inherit"]});
  let browser;
  try {
    const url = await new Promise((resolve,reject) => {
      child.stdout.once("data", data=>resolve(data.toString().trim()));
      child.once("error",reject);
      child.once("exit",()=>reject(Error("server stopped")));
    });
    browser = await chromium.launch({channel:"msedge",headless:true});
    const p = await browser.newPage({viewport:{width:1100,height:720}});
    p.setDefaultTimeout(10000);
    const errors = [];
    p.on("pageerror", e=>errors.push(e.message));
    const wait = state => p.waitForSelector('.tileStatus[data-state="'+state+'"]',{state:"attached"});
    const status = () => p.locator(".tileStatus").textContent();
    await p.route("**/api/ssh/list",route=>route.fulfill({json:{path:"/cases",
      rows:Array.from({length:10616},(_,i)=>["sample"+(10616-i)+".tiff",false])}}));
    await p.goto(url);
    await wait("ready");
    console.log("home",await status());
    await p.click("#ssh");
    await p.fill("#alias","local-test");
    await p.click("#listSSH");
    await p.waitForSelector("#sshNext");
    assert.equal(await p.locator("#entries button").count(),101);
    await p.click("#sshNext");
    assert.match(await p.locator("#entries button").nth(1).textContent(),/sample101\.tiff/);
    await p.fill("#filterSSH","SAMPLE10616");
    assert.equal(await p.locator("#entries button").count(),2);
    await p.click("#close");
    console.log("PASS pagination & global search");
    let resume;
    const gate = new Promise(r=>resume=r);
    let block=true,fail=true;
    await p.route("**/tiles/**", async route=>{
      if(route.request().url().includes("/12/")){
        if(block) await gate;
        if(fail) return route.abort();
      }
      return route.continue();
    });
    await p.click("#scale");
    await p.locator("#popup button").last().click();
    await wait("loading");
    await p.waitForTimeout(650);
    assert.match(await status(),/正在加载/);
    assert.equal(await p.locator(".pane").getAttribute("data-loaded"),"");
    console.log("PASS pending detail",await status());
    block=false; resume();
    await wait("error");
    await p.waitForTimeout(500);
    assert.equal(await p.locator(".pane").getAttribute("data-loaded"),"");
    console.log("PASS failed detail",await status());
    fail=false;
    await p.click(".retryTile");
    await wait("ready");
    console.log("PASS retry",await status());
    assert.match(await status(),/原图已加载/);
    await p.click("#home");
    await p.waitForTimeout(500);
    await wait("ready");
    console.log("fit",await status());
    assert.deepEqual(errors,[]);
  } finally {
    if(browser) await browser.close();
    child.kill();
  }
})().catch(e=>{console.error(e);process.exitCode=1;});
