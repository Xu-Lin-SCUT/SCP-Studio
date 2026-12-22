const {chromium}=require("playwright-core"),assert=require("node:assert/strict");
(async()=>{
 const b=await chromium.launch({channel:"msedge",headless:true});
 const p=await b.newPage({viewport:{width:1350,height:820}});
 const errors=[];
 p.on("pageerror",e=>errors.push(e.message));
 p.on("dialog",d=>d.accept());
 p.setDefaultTimeout(12000);
 try{
  await p.goto("http://127.0.0.1:"+process.argv[2]+"/");
  await p.locator("#scale").filter({hasText:"×"}).waitFor();
  await p.evaluate(()=>document.body.dataset.nativeSave="1");
  let exports=0;
  await p.route("**/api/export?*",async route=>{
    exports++;
    await route.fulfill({json:{saved:false}});
  });
  await p.keyboard.press("Meta+s");
  await p.waitForFunction(()=>document.querySelector("#toast").textContent.includes("已取消导出"));
  await p.keyboard.press("Control+s");
  await p.waitForFunction(()=>document.querySelector("#toast").textContent.includes("已取消导出"));
  await p.waitForTimeout(200);
  assert.equal(exports,2);
  await p.click('[data-tab="layers"]');
  await p.click("#heatLocal");
  const loaded=()=>p.locator("#heatNote").filter({hasText:"已加载"}).waitFor();
  await loaded();
  await p.selectOption("#heatPalette","2");
  await p.selectOption("#heatNorm","3");
  await p.fill("#heatMax","255");
  await p.fill("#heatThreshold","230");
  await p.locator("#heatSmooth").press("ArrowRight");
  await p.locator("#heatOpacity").press("ArrowRight");
  await p.waitForTimeout(500);
  await loaded();
  await p.hover(".pane");
  await p.waitForSelector(".heatTip");
  console.log(await p.innerText(".heatTip"));
  await p.click("#heatSSH");
  await p.selectOption("#loginMode","password");
  await p.fill("#address","127.0.0.1");
  await p.fill("#port",process.argv[3]);
  await p.fill("#user","tester");
  await p.fill("#password","loopback-test-only");
  await p.selectOption("#minutes","1440");
  await p.check("#filesOnly");
  await p.click("#listSSH");
  await p.click('[data-name="a.csv"]');
  await p.waitForSelector("dialog",{state:"hidden"});
  await loaded();
  await p.hover(".pane");
  await p.waitForSelector(".heatTip");
  assert.match(await p.innerText(".heatTip"),/136/);
  await p.click("#heatRemove");
  await p.click("#heatSSH");
  assert.equal(await p.inputValue("#password"),"");
  await p.click("#listSSH");
  await p.waitForSelector('[data-name="a.csv"]');
  assert.match(await p.innerText("#sessionNote"),/14[34]\d/);
  await p.keyboard.press("Escape");
  await p.click("#ssh");
  await p.waitForFunction(()=>document.querySelector("#loginMode")?.disabled===false);
  await p.selectOption("#loginMode","password");
  await p.selectOption("#accounts",{index:1});
  await p.click("#computeSettings");
  await p.waitForFunction(()=>document.querySelector("#cpHost")?.disabled===false);
  assert.match(await p.inputValue("#cpHost"),/^tester@127\.0\.0\.1:\d+ · 密码登录/);
  await p.click("#cpUse");
  await p.waitForFunction(()=>document.querySelector("#loginMode")?.value==="password");
  assert.equal(await p.inputValue("#user"),"tester");
  await p.keyboard.press("Escape");
  for (const remote of [false,true]){
    for (const ext of ["npy","npz","h5","hdf5","pt","pth","pkl","pickle","csv","json","png","tif","tiff"]){
      const image=["png","tif","tiff"].includes(ext);
      if(remote){
        await p.click("#ssh");
        await p.waitForFunction(()=>document.querySelector("#loginMode")?.disabled===false);
        await p.selectOption("#loginMode","password");
        await p.selectOption("#accounts",{index:1});
        await p.check("#filesOnly");
        if(image)await p.check("#asHeat");
        await p.click("#listSSH");
        await p.click('[data-name="a.'+ext+'"]');
      }else await p.click(image?"#heatLocal":"#open");
      await loaded();
      assert.equal(await p.innerText(".heatPanel b"),"a."+ext);
      await p.mouse.move(10,10);
      await p.hover(".pane");
      await p.waitForSelector(".heatTip");
      assert.match(await p.innerText(".heatTip"),/136/);
      await p.click("#heatRemove");
      console.log("PASS",remote?"SSH":"local",ext);
    }
  }
  await p.click("#heatSSH");
  await p.waitForFunction(()=>document.querySelector("#loginMode")?.value==="password");
  await p.click("#logout");
  await p.waitForFunction(()=>document.querySelector("#logout").disabled);
  assert.deepEqual(errors,[]);
  console.log("PASS browser controls, local and SSH overlay, hover, reuse, logout");
 }catch(e){
  console.log(errors,await p.locator("body").innerText().then(s=>s.slice(-620)));
  throw e;
 }finally{await b.close();}
})().catch(e=>{console.error(e);process.exitCode=1;});
