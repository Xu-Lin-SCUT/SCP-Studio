const { chromium } = require("playwright-core"),
  fs = require("fs"),
  assert = require("node:assert/strict");
const url = process.env.SCP_URL || "http://127.0.0.1:18763/";
(async () => {
  const b = await chromium.launch({ channel: "msedge", headless: true });
  const p = await b.newPage({
    viewport: process.argv.includes("--bench")
      ? { width: 1440, height: 878 }
      : { width: 1440, height: 900 },
    deviceScaleFactor: process.argv.includes("--bench") ? 2 : 1,
  });
  const err = [];
  p.on("pageerror", (e) => {
    console.log(e);
    err.push(e.message);
  });
  p.on("console", (m) => {
    if (["warning", "error"].includes(m.type()))
      console.log(m.text().slice(0, 320));
  });
  p.on("response", (r) => {
    if (!r.ok()) console.log(r.status(), r.url());
  });
  p.on("dialog", async (d) => {
    console.log(d.message());
    await d.accept();
  });
  try {
    if (process.argv.includes("--interactions")) {
      assert(process.env.SCP_URL);
      await p.goto(url);
      return await require("./interactions.cjs")(p, false);
    }
    if (!process.argv.includes("--bench")) {
      await p.goto(url);
      await p.waitForTimeout(1800);
      console.log(await p.locator("body").innerText());
      await p.screenshot({ path: "tests/workspace.png" });
    }
    if (process.argv.includes("--bench")) {
      const real = process.argv.includes("--real");
      await p.goto(url + "?benchmark=" + (real ? "real" : "1"));
      await p.waitForFunction(() => window.report, null, { timeout: 55000 });
      const report = await p.evaluate(() => window.report);
      console.log({
        ...report,
        backend: { ...report.backend, test: report.backend?.test?.rejected },
      });
      fs.writeFileSync(
        real ? "tests/real-web.json" : "tests/web.json",
        JSON.stringify(report, null, 2),
      );
      if (real) {
        await p.screenshot({ path: "tests/real-web.png" });
        assert.equal(report.backend.test.rejected.length, 0);
      }
    } else if (process.argv.includes("--test")) {
      assert(process.env.SCP_URL, "use python tests/run_browser.py --test");
      assert(
        await p
          .locator(".navigatorBox img")
          .evaluate((i) => i.naturalWidth > 0 && i.width > 20),
      );
      const click = (s) => p.locator(s).click({ timeout: 4000 });
      const draw = async (x, y, u, v) => {
        await p.mouse.move(x, y);
        await p.mouse.down();
        await p.mouse.move(u, v, { steps: 8 });
        await p.mouse.up();
      };
      await click("#tool2");
      await draw(380, 250, 600, 450);
      await p.locator("[data-item]").first().waitFor({ timeout: 3000 });
      await click("#tool1");
      await p.mouse.click(500, 440);
      await click("#tool4");
      await draw(530, 380, 610, 540);
      await click("#tool3");
      for (const [x, y] of [
        [300, 200],
        [450, 260],
        [410, 410],
        [300, 200],
      ])
        await p.mouse.click(x, y);
      assert.equal(await p.locator("[data-item]").count(), 4);
      await click("#tool5");
      await draw(300, 200, 320, 210);
      await p.keyboard.press("Delete");
      assert.equal(await p.locator("[data-item]").count(), 3);
      await p.keyboard.press("Control+z");
      const [dl] = await Promise.all([
        p.waitForEvent("download", { timeout: 4500 }),
        p.keyboard.press("Control+s"),
      ]);
      const json = JSON.parse(fs.readFileSync(await dl.path()));
      assert.equal(Object.keys(json.annotation).length, 4);
      console.log(json.annotation);
      await p.waitForFunction(() =>
        document.querySelector("#saved").textContent.includes("已保存"),
      );
      await p.reload();
      await p.locator("[data-item]").first().waitFor({ timeout: 4000 });
      assert.equal(await p.locator("[data-item]").count(), 4);
      await click("#clear");
      const chooseFile = async (selector, object) => {
        const [chooser] = await Promise.all([
          p.waitForEvent("filechooser", { timeout: 3000 }),
          click(selector),
        ]);
        await chooser.setFiles({
          name: "export.json",
          mimeType: "application/json",
          buffer: Buffer.from(JSON.stringify(object)),
        });
      };
      await chooseFile("#review", json);
      await p.locator("[data-item]").first().waitFor({ timeout: 4000 });
      assert.equal(await p.locator("[data-item]").count(), 4);
      await p.selectOption("#classify", "1");
      await click("#next");
      await click("#clear");
      const legacy = JSON.parse(
        fs.readFileSync("tests/legacy-marks.json", "utf8"),
      );
      await chooseFile("#import", legacy);
      await p.locator("[data-item]").nth(3).waitFor();
      const [back] = await Promise.all([
        p.waitForEvent("download", { timeout: 6500 }),
        p.keyboard.press("Control+s"),
      ]);
      const result = JSON.parse(fs.readFileSync(await back.path(), "utf8"));
      result.image_path = legacy.image_path;
      fs.writeFileSync("tests/roundtrip.json", JSON.stringify(result, null, 2));
      assert.deepEqual(result, legacy);
      await click("#clear");
      await click("#tool0");
      await p.mouse.move(500, 380);
      const oldScale = await p.locator("#scale").innerText();
      await p.mouse.wheel(0, -120);
      await p.waitForTimeout(500);
      assert.notEqual(await p.locator("#scale").innerText(), oldScale);
      await click(".navigatorBox>div");
      await click("#home");
      await p.waitForTimeout(400);
      const [shot] = await Promise.all([
        p.waitForEvent("download", { timeout: 4500 }),
        click("#capture"),
      ]);
      assert(fs.statSync(await shot.path()).size > 5000);
      await click("[data-tab=info]");
      await p.selectOption("#mode", "h");
      await p.waitForTimeout(800);
      await click("#compare");
      await click("#popup button:first-child");
      await p.waitForTimeout(800);
      await p.screenshot({ path: "tests/pair.png" });
      assert.equal(await p.locator(".pane").count(), 2);
      await click("#match");
      for (const shift of [0, 560])
        for (const [x, y] of [
          [170, 250],
          [360, 240],
          [370, 430],
          [200, 410],
        ])
          await p.mouse.dblclick(x + shift, y);
      await click("#fit");
      await p.locator("#writeMatrix").waitFor({ timeout: 4000 });
      const [npy] = await Promise.all([
        p.waitForEvent("download", { timeout: 4500 }),
        click("#writeMatrix"),
      ]);
      const [load] = await Promise.all([
        p.waitForEvent("filechooser", { timeout: 3000 }),
        click("#readMatrix"),
      ]);
      await load.setFiles(await npy.path());
      await click("#hide");
      await click("[data-tab=layers]");
      await click("#grid");
      await chooseFile("#json", {
        properties: {
          nucleus_info: {
            A: { type: 1, color: [250, 40, 10] },
            B: { type: 2, color: [50, 250, 10] },
          },
          nucleus_diff_info: { FP: { color: [255, 0, 0] } },
          heatmap_info: { downsample: 500 },
          contour_info: { T: { type: 1, color: [50, 100, 200] } },
        },
        nucleus_info: {
          type: [1],
          center: [[1110, 1483]],
          contour: [
            [
              [1100, 1470],
              [1120, 1470],
              [1120, 1490],
              [1100, 1490],
            ],
          ],
        },
        nucleus_diff_info: { center: [[300, 300]], diff_array: ["FP"] },
        heatmap_info: {
          H: [
            [0, 0.5],
            [0.7, 1],
          ],
        },
        contour_info: {
          contour: [
            [
              [100, 100],
              [400, 500],
              [900, 800],
            ],
          ],
          type: [1],
        },
      });
      await p.locator("#nexport").waitFor({ timeout: 4000 });
      assert.equal(await p.locator("[data-layer]").count(), 5);
      await click("#home");
      await p.waitForTimeout(500);
      await p.mouse.dblclick(560, 486);
      await click('[data-n="1"]');
      const [exported] = await Promise.all([
        p.waitForEvent("download", { timeout: 4500 }),
        click("#nexport"),
      ]);
      assert(fs.statSync(await exported.path()).size > 100);
      await p.waitForTimeout(400);
      assert.equal(err.length, 0);
      console.log("PASS");
    }
  } finally {
    await b.close();
  }
})().catch((e) => {
  console.error(e);
  process.exitCode = 1;
});
