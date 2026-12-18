const assert = require("node:assert/strict");
module.exports = async function (p, native) {
  const checks = [],
    errors = [];
  p.on("pageerror", (e) => errors.push(e.message));
  if (native) p.on("dialog", (d) => d.accept());
  p.setDefaultTimeout(6500);
  const click = (sel) => p.locator(sel).first().click();
  const count = async (n) =>
    assert.equal(await p.locator("[data-item]").count(), n);
  const done = (title) => {
    checks.push(title);
    console.log("PASS", title);
  };
  const draw = async (x, y, a, b) => {
    await p.mouse.move(x, y);
    await p.mouse.down();
    await p.mouse.move(a, b, { steps: 10 });
    await p.mouse.up();
  };
  await p.locator("#scale").filter({ hasText: "×" }).waitFor();
  await p.waitForTimeout(600);
  const box = await p.locator(".pane").boundingBox();
  const x = box.x + box.width / 2,
    y = box.y + box.height / 2;
  await click("#library");
  await click("#history");
  await p.locator("[data-id]").first().dblclick();
  await p.locator("dialog").waitFor({ state: "hidden" });
  done("library / recent / double click");
  await click("#mag");
  await p.keyboard.press("End");
  await p.waitForFunction(
    () => document.querySelector("#scale").innerText === "40.0×",
  );
  await click("#scale");
  await p.getByText("4×", { exact: true }).last().click();
  await p.waitForTimeout(500);
  assert.equal(await p.locator("#scale").innerText(), "4.0×");
  await click("#home");
  await p.waitForTimeout(500);
  done("zoom slider + 4x + fit");
  await p.mouse.move(x, y);
  await p.mouse.wheel(0, -120);
  await p.waitForTimeout(450);
  await draw(x, y, x + 40, y + 60);
  await click(".navigatorBox>div");
  await p.mouse.click(x, y, { button: "right" });
  assert.equal(await p.locator("#popup button").count(), 17);
  const upstream = require("./legacy.json");
  assert.deepEqual(
    (await p.locator("#popup button").allTextContents()).slice(0, 15),
    upstream.contextMenu.filter(Boolean),
  );
  await p.locator("#popup button").nth(2).click();
  assert.equal(await p.locator("#status").innerText(), "矩形");
  await p.keyboard.press("Escape");
  done("wheel / pan / navigator / context menu");
  await click("#tool2");
  await draw(x - 140, y - 60, x + 60, y + 60);
  await count(1);
  await click("#tool1");
  await p.mouse.click(x, y);
  await count(2);
  await click("#tool4");
  await draw(x - 100, y, x + 90, y + 60);
  await count(3);
  await click("#tool3");
  await p.mouse.click(x, y);
  await p.keyboard.press("Escape");
  await count(3);
  for (const [dx, dy] of [
    [-50, -60],
    [100, -20],
    [10, 100],
    [-50, -60],
  ])
    await p.mouse.click(x + dx, y + dy);
  await count(4);
  for (const method of ["Enter","dbl","button","near"]) {
    await p.mouse.click(x - 75,y - 55);
    await p.mouse.click(x + 100,y - 35);
    if (method === "dbl") await p.mouse.dblclick(x,y+88);
    else {
      await p.mouse.click(x,y+88);
      if (method === "button") await click("#finishPoly");
      else if (method === "near") await p.mouse.click(x-66,y-53);
      else await p.keyboard.press("Enter");
    }
    await count(5);
    assert.ok(await p.locator("#polyActions").isHidden());
    await p.keyboard.press("Control+z");
    await count(4);
  }
  await p.mouse.move(x-60,y-40);
  await p.mouse.down();
  await p.mouse.move(x+65,y-40,{steps:8});
  await p.mouse.move(x+65,y+65,{steps:8});
  await p.mouse.up();
  const vertices = await p.locator("#vertexCount").innerText();
  await p.mouse.move(x-60,y+60,{steps:12});
  assert.equal(await p.locator("#vertexCount").innerText(),vertices);
  await click("#finishPoly");
  await count(5);
  await p.keyboard.press("Control+z");
  await count(4);
  await p.mouse.click(x,y);
  await click("#cancelPoly");
  await count(4);
  done("freehand release / finish / cancel");
  done("polygon Enter / double click / button / snap");
  done("rectangle / fixed / ruler / polygon / Esc");
  await click("#tool5");
  await draw(x - 50, y - 60, x - 70, y - 80);
  await p.keyboard.press("Delete");
  await count(3);
  await p.keyboard.press("Control+z");
  await count(4);
  await p.keyboard.press("Control+y");
  await count(3);
  await p.locator("[data-item]").first().click({ button: "right" });
  await click("#popup button:last-child");
  await count(2);
  await click("#addCat");
  await p.fill("#label", "audit");
  await click("#applyCat");
  assert.equal(await p.locator(".cat").count(), 4);
  await p.locator(".cat").last().click({ button: "right" });
  await click("#popup button:first-child");
  await p.fill("#label", "new");
  await click("#applyCat");
  assert((await p.locator(".cat").last().innerText()).includes("new"));
  done("edit / delete / undo / redo / labels / list context menu");
  await p.waitForFunction(() =>
    document.querySelector("#saved").innerText.includes("已保存"),
  );
  await p.reload();
  await p.locator("[data-item]").first().waitFor();
  await count(2);
  done("draft reopen");
  await click("#visible");
  await click("#visible");
  await click("#clear");
  await count(0);
  await click("[data-tab=info]");
  for (const mode of ["h", "dab", "norm", "rgb"]) {
    await p.selectOption("#mode", mode);
    await p.waitForFunction(
      (m) => document.querySelector(".pane").dataset.loaded === m,
      mode,
      { timeout: 25000 },
    );
  }
  done("show + hide / clear / stains");
  await click("#compare");
  await click("#popup button:first-child");
  await p.waitForTimeout(700);
  await click("#match");
  for (const q of await p.locator(".pane").all()) {
    const b = await q.boundingBox();
    for (const [u, v] of [
      [0.28, 0.25],
      [0.7, 0.25],
      [0.7, 0.62],
      [0.28, 0.62],
    ])
      await p.mouse.dblclick(b.x + u * b.width, b.y + v * b.height);
  }
  await click("#fit");
  await p.locator("#writeMatrix").waitFor();
  await click("#sync");
  await click("#hide");
  await click("[data-tab=layers]");
  await click("#grid");
  done("pair / double click registration / unsync / hide / grid");
  assert.deepEqual(errors, []);
  const report = {
    ok: true,
    checks,
    errors,
    viewport: await p.evaluate(() => [innerWidth, innerHeight]),
  };
  if (native)
    await p
      .evaluate((m) => window.chrome.webview.postMessage(m), report)
      .catch(() => {});
  else
    require("node:fs").writeFileSync(
      "tests/ui-web.json",
      JSON.stringify(report),
    );
};
