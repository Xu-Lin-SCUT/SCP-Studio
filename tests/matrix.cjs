const {chromium}=require('playwright-core'),assert=require('node:assert/strict'),fs=require('node:fs');
(async()=>{
const browser=await chromium.launch({channel:'msedge',headless:true});
const report={screens:[],errors:[]},url=process.env.SCP_URL;
try{
 for(const [width,height,deviceScaleFactor] of [[1920,1080,1],[1366,768,1.25],[1024,640,1.5],[800,600,2],[683,384,2]]){
  const p=await browser.newPage({viewport:{width,height},deviceScaleFactor});
  p.on("pageerror",e=>report.errors.push(e.message));
  await p.goto(url);
  await p.waitForSelector('.pane[data-loaded=rgb]');
  const missed=await p.evaluate(()=>['#save','#ssh','#open','#tool5','#undo','#home','#scale'].filter(s=>{
   let b=document.querySelector(s),r=b.getBoundingClientRect();return !b.contains(document.elementFromPoint(r.x+r.width/2,r.y+r.height/2))
  }));
  await p.click('#ssh',{timeout:5000});
  await p.waitForSelector('#alias:enabled');
  await p.click('#close');
  report.screens.push([width,height,deviceScaleFactor,missed]);
  console.log('screen',report.screens.at(-1));
  await p.close();
 }
 const p=await browser.newPage({viewport:{width:1440,height:900}});
 p.on('pageerror',e=>report.errors.push(e.message));
 await p.goto(url);
 await p.waitForSelector('.pane[data-loaded=rgb]');
 const start=Date.now();
 await p.evaluate(async()=>{
 const lib=await (await fetch('/api/library')).json();
 const id=lib.files[0].id;
 const doc={cats:{test:[255,0,0,255]},mpp:[.5,.5],items:Array.from({length:100000},(_,i)=>{
 const x=i%400*5,y=Math.floor(i/400)*10;
 return {type:'test',color:[255,0,0,255],tool:'矩形',location:[[x,y],[x+4,y+9]]};
 })};
 const r=await fetch('/api/draft',{method:'POST',headers:{'X-SCP':'1'},body:JSON.stringify({id,rev:0,doc})});
 if(!r.ok)throw Error(await r.text());
 });
 await p.reload();
 await p.waitForSelector('.pane[data-loaded=rgb]');
 assert.equal(await p.locator('[data-item]').count(),100);
 report.loadMs=Date.now()-start;
 await p.click('#nextPage');
 await p.click('[data-item="101"]');
 const count=async n=>{
 await p.waitForFunction(()=>document.querySelector('#saved').innerText.includes('已保存'));
 const result=await p.evaluate(async()=>{
 const id=(await (await fetch('/api/library')).json()).files[0].id;
 return (await (await fetch('/api/slide/'+id)).json()).doc.items.length});
 assert.equal(result,n);
 };
 await p.keyboard.press('Delete');await count(99999);
 await p.keyboard.press('Control+z');await count(100000);
 await p.reload();await p.waitForSelector('[data-item]');
 await count(100000);
 report.saved=true;
 console.log('PASS 100k',report.loadMs);
 let down=true;
 await p.route('**/api/slide/*',async route=>{const r=await route.fetch();await route.fulfill({response:r,json:{...await r.json(),remote:true}})});
 await p.route('**/tiles/**',route=>down?route.abort():route.continue());
 await p.reload();
 await p.waitForSelector('.retryTile:visible',{timeout:15000});
 down=false;
 await p.click('.retryTile');
 await p.waitForSelector('.pane[data-loaded=rgb]');
 await count(100000);
 report.recovered=true;
 assert.deepEqual(report.errors,[]);
 assert(report.screens.every(row=>!row[3].length));
}finally{fs.writeFileSync('.local/matrix.json',JSON.stringify(report));await browser.close()}
})().catch(e=>{console.error(e);process.exitCode=1});
