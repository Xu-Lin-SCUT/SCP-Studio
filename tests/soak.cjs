const fs=require("node:fs"),assert=require("node:assert/strict");
module.exports=async (page,pid)=>{
 const errors=[], samples=[], start=Date.now();
 const duration=Number(process.env.SOAK_SECONDS||1800)*1000;
 page.on("pageerror",e=>errors.push(e.message));
 page.on("crash",()=>errors.push("crash"));
 page.on("response",r=>{if(r.status()>=400) errors.push(String(r.status()))});
 const cdp=await page.context().newCDPSession(page);
 await cdp.send("Performance.enable");
 const ready=()=>page.locator('.pane[data-loaded="rgb"]').first().waitFor({timeout:25000});
 await ready();
 let n=0;
 do {
   await page.locator("#in").click();
   await page.mouse.move(420,330);
   await page.mouse.down();
   await page.mouse.move(518,388,{steps:6});
   await page.mouse.up();
   await page.locator("#home").click();
   await page.waitForTimeout(650);
   await ready();
   if(n%5===0){
    await page.click("#close0");
    await page.locator("[data-id]").first().dblclick();
    await ready();
   }
   if(n%10===0){
     const health=await page.evaluate(async()=>await (await fetch("/api/health")).json());
     const metrics=Object.fromEntries((await cdp.send("Performance.getMetrics")).metrics.map(m=>[m.name,m.value]));
     samples.push({n,seconds:Math.round((Date.now()-start)/1000),rss:health.rss,cache:health.bytes,heap:metrics.JSHeapUsedSize,nodes:metrics.Nodes,panes:await page.locator(".pane").count()});
     assert.equal(samples.at(-1).panes,1);
     fs.writeFileSync(".local/soak-rc2.json",JSON.stringify({samples,errors}));
   }
   n++;
   await page.waitForTimeout(3500);
 }while(Date.now()-start<duration);
 assert.deepEqual(errors,[]);
 const result={cycles:n,seconds:Math.round((Date.now()-start)/1000),samples,errors};
 fs.writeFileSync(".local/soak-rc2.json",JSON.stringify(result));
 console.log("PASS",n,result.seconds);
 await page.evaluate(()=>window.chrome.webview.postMessage({soak:true}));
};
