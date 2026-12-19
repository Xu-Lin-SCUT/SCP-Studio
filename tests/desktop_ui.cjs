// Use a fresh local automation profile, never the user's Edge profile.
const { spawn } = require("node:child_process");
const { chromium } = require("playwright-core");
const fs = require("node:fs"),
  path = require("node:path");
const sleep = (t) => new Promise((r) => setTimeout(r, t));
(async () => {
  const dir = fs.mkdtempSync(path.resolve(".local/ui-"));
  const child = spawn(path.resolve(process.env.SCP_TEST_EXE || "desktop/SCP-Studio.exe"), ["--ui-check"], {
    env: {
      ...process.env,
      WEBVIEW2_USER_DATA_FOLDER: dir,
      WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS: "--remote-debugging-port=0",
    },
    windowsHide: true,
  });
  let page, browser;
  try {
    let port;
    for (let i = 0; i < 160 && !port; i++) {
      for (const sub of ["EBWebView", ""]) {
        const f = path.join(dir, sub, "DevToolsActivePort");
        if (fs.existsSync(f))
          port = fs.readFileSync(f, "utf8").split(/\r?\n/)[0];
      }
      await sleep(250);
    }
    if (!port) throw Error("WebView2 test endpoint unavailable");
    browser = await chromium.connectOverCDP("http://127.0.0.1:" + port);
    for (let i = 0; i < 80 && !page; i++) {
      page = browser
        .contexts()
        .flatMap((c) => c.pages())
        .find((p) => p.url().includes("?desktop=1"));
      await sleep(200);
    }
    if (!page) throw Error("SCP test page unavailable");
    if (process.argv.includes("--soak")) await require("./soak.cjs")(page, child.pid);
    else await require("./interactions.cjs")(page, true);
  } catch (err) {
    console.error(err);
    process.exitCode = 1;
    if (page)
      await page
        .evaluate(() => window.chrome.webview.postMessage({ ok: false }))
        .catch(() => {});
    else child.kill();
  } finally {
    if (browser) await browser.close().catch(() => {});
  }
})();
