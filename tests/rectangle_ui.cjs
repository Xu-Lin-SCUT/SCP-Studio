const {chromium}=require("playwright-core"),assert=require("node:assert/strict");
(async()=>{
 const b=await chromium.launch({channel:"msedge",headless:true});
 try{
  const p=await b.newPage({viewport:{width:1320,height:800}});
  const errors=[];
  p.on("pageerror",e=>errors.push(e.message));
  p.setDefaultTimeout(6000);
  await p.goto("http://127.0.0.1:"+process.argv[2]+"/");
  await p.locator("#scale").filter({hasText:"×"}).waitFor();
  await p.click("#tool1");
  const pane=await p.locator(".pane").first().boundingBox();
  const x=pane.x+pane.width/2,y=pane.y+pane.height/2;
  await p.mouse.click(x,y);
  const dim=p.locator("#rectSize");
  assert.match(await dim.innerText(),/512 × 512 px/);
  await p.click('[data-tab="info"]');
  await p.fill("#m0","0.25");
  await p.fill("#m1","0.5");
  await p.click("#calibrate");
  await p.click('[data-tab="marks"]');
  assert.match(await dim.innerText(),/128 × 256 μm/);
  await p.click("#tool2");
  await p.mouse.move(x+80,y+40);
  await p.mouse.down();
  await p.mouse.move(x-80,y-40,{steps:8});
  await p.mouse.up();
  const dims=await dim.innerText();
  console.log(dims);
  assert.match(dims,/原图宽 × 高/);
  assert.match(dims,/实际宽 × 高/);
  assert.doesNotMatch(dims,/-\d/);
  await p.click("#tool0");
  await p.click('[data-item="0"]');
  assert.match(await dim.innerText(),/128 × 256 μm/);
  await p.mouse.click(x-255,y-255);
  await p.waitForFunction(()=>document.querySelector(".item.active")?.dataset.item==="1");
  assert.equal(await dim.innerText(),dims);
  const unknown=await p.evaluate(async()=> {
    const {rectangleSize}=await import("/marks.js");
    return rectangleSize({tool:"矩形",location:[[15,80],[5,20]]},[null,null]);
  });
  assert.deepEqual(unknown,{pixels:"10 × 60 px",physical:null});
  assert.deepEqual(errors,[]);
  console.log("PASS fixed, reverse drag, XY calibration, canvas and list selection, missing MPP");
 }finally{await b.close();}
})().catch(e=>{console.error(e);process.exitCode=1;});
