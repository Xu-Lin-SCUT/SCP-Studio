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
    async function checkLayout(page) {
      const collisions = await page.evaluate(() => {
        const rect = el => el.getBoundingClientRect();
        const overlaps = (a,b) => a.left < b.right && a.right > b.left &&
            a.top < b.bottom && a.bottom > b.top;
        const issues = [];
        for (const el of document.querySelectorAll(".tileStatus")) {
          const box = rect(el);
          if (!box.width) continue;
          const pane = rect(el.closest(".pane"));
          if (box.left < pane.left || box.right > pane.right) issues.push("clipped");
          for (const control of document.querySelectorAll(".magControl,#tools,.paneName")) {
            const other = rect(control);
            if (other.width && overlaps(box,other)) issues.push([control.id || control.className,box.toJSON(),other.toJSON()]);
          }
        }
        return issues;
      });
      assert.deepEqual(collisions,[]);
    }
    console.log("home",await status());
    assert.match(await p.locator(".tab.active").innerText(),/示例/);
    assert.match(await p.locator("#sourceScale").innerText(),/20× · 0.499/);
    await p.click("#sourceScale");
    assert.equal(await p.locator(".levelRow").count(),1);
    assert.match(await p.locator(".levelRow").innerText(),/20×/);
    console.log("PASS sample, MPP and source levels");
    await p.waitForSelector("#mag:visible");
    await checkLayout(p);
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
    await checkLayout(p);
    console.log("PASS pending detail",await status());
    block=false; resume();
    await wait("error");
    await p.waitForTimeout(500);
    assert.equal(await p.locator(".pane").getAttribute("data-loaded"),"");
    console.log("PASS failed detail",await status());
    fail=false;
    await p.click(".retryTile");
    await wait("ready");
    await checkLayout(p);
    console.log("PASS retry",await status());
    assert.match(await status(),/原图已加载/);
    await p.click("#home");
    await p.waitForTimeout(500);
    await wait("ready");
    console.log("fit",await status());
    for (const [width,height,deviceScaleFactor] of [[1366,768,1.25],[1024,640,1.5],[800,600,2],[740,540,2]]) {
      const page = await browser.newPage({viewport:{width,height},deviceScaleFactor});
      page.setDefaultTimeout(9000);
      await page.goto(url);
      await page.waitForSelector('.pane[data-loaded="rgb"]');
      await checkLayout(page);
      await page.click("#compare");
      await page.click("#popup button:first-child");
      await page.waitForSelector('.pane:nth-child(2)[data-loaded="rgb"]');
      await checkLayout(page);
      await page.close();
      console.log("PASS single / pair",width,height,deviceScaleFactor);
    }
    await p.route("**/api/slide/*",async route=>{
      const response = await route.fetch();
      const json = await response.json();
      await route.fulfill({response,json:{...json,mpp:[.25,.25],power:null,
        levels:2,pyramid:[{width:2220,height:2967,downsample:1},{width:1110,height:1484,downsample:2}]}});
    });
    await p.reload();
    await wait("ready");
    assert.match(await p.locator("#sourceScale").innerText(),/≈40× · 0.25/);
    await p.click("#sourceScale");
    assert.match(await p.locator(".levelRow").nth(1).innerText(),/≈20×.*0.5/s);
    console.log("PASS MPP estimate and multilevel readout");
    assert.deepEqual(errors,[]);
  } finally {
    if(browser) await browser.close();
    child.kill();
  }
})().catch(e=>{console.error(e);process.exitCode=1;});
