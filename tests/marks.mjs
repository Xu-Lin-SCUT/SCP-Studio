// Run with node tests/marks.mjs. No server or workspace database needed.
import assert from "node:assert/strict";
import { existsSync, readFileSync } from "node:fs";

const elements = new Map();
let input;
globalThis.window = { addEventListener() {} };
globalThis.document = {
  addEventListener() {},
  querySelector(key) {
    if (!elements.has(key)) elements.set(key, {});
    return elements.get(key);
  },
  querySelectorAll: () => [],
  createElement: () => (input = { click() {} }),
};
const { Drawing, Record, validate } = await import("../web/marks.js");
const { marks } = await import("../web/sidebar.js");
const drafts = [];
globalThis.fetch = async (url, options) => {
  if (url === "/api/preferences") return { ok: true, json: () => ({}) };
  assert.equal(url, "/api/draft");
  const body = JSON.parse(options.body);
  drafts.push(body);
  return { ok: true, json: () => ({ rev: body.rev + 1 }) };
};
const meta = {
  name: "CMU-1-Small-Region.svs", id: "sample", rev: 0,
  width: 2220, height: 2967, mpp: [0.5, 0.5],
};
meta.path = meta.name;
const rec = new Record(meta, () => {});
const app = {};
const pane = app.active = {
  app, rec, meta, tool: 2, ready: true,
  canvas: { setPointerCapture() {} },
  factor: () => 1, world: (x, y) => [x, y], redraw() {},
};
const draw = pane.draw = new Drawing(pane);
const event = (x, y, pointerId = 1) => ({ offsetX: x, offsetY: y, pointerId });
draw.start(event(10, 10));
draw.end(event(500, 500, 2));
assert.equal(rec.items.length, 0);
draw.end(event(210, 210));
pane.tool = 3;
for (const e of [event(20, 20), event(100, 100), event(100, 20)]) {
  draw.start(e);
  draw.end(e);
}
draw.finish();
rec.undo();
rec.undo(true);
await rec.queue;
assert.deepEqual(drafts.map(d => [d.rev, d.doc.items.length]), [[0,1],[1,2],[2,1],[3,2]]);
assert.deepEqual(drafts[0].doc.items[0].location, [[10,10],[210,210]]);
pane.tool = 5;
draw.start(event(210, 210));
rec.sel = 1;
draw.end(event(450, 450));
assert.equal(rec.items[1].tool, "多边形");
const sample = new URL("legacy-marks.json", import.meta.url);
const raw = existsSync(sample) ? JSON.parse(readFileSync(sample)) : rec.export();
assert.ok(validate(raw, meta).items.length);
assert.throws(() => validate({ ...raw, annotation: true }, meta));
marks(app);
elements.get("#review").onclick();
input.files = [{ text: async () => JSON.stringify(raw) }];
const importing = input.onchange();
app.active = {};
await importing;
assert.match(elements.get("#toast").textContent, /已切换/);
assert.equal(rec.items.length, 2);
app.active = pane;
pane.tool = 3;
draw.start(event(30, 30));
draw.end(event(30, 30));
const dialog = document.querySelector("dialog");
dialog.showModal = dialog.close = () => {};
document.querySelectorAll = key => key === "[data-cat]" ? [{}] : [];
marks(app);
elements.get("#edit0").onclick({ stopPropagation() {} });
document.querySelector("#label").value = "新类别";
document.querySelector("#color").value = "#ff0000";
elements.get("#applyCat").onclick();
await rec.queue;
assert.equal(draw.tmp, null);
assert.ok(drafts.at(-1).doc.items.every(a => a.type === "新类别" && a.color));
console.log("Annotation regression checks passed");
