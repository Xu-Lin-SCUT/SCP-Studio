// node tests/volume.mjs — in-memory draft endpoint and counting Canvas.
import assert from "node:assert/strict";

const el = { style: {}, firstElementChild: { style: {} } };
globalThis.window = globalThis.document = {
  addEventListener() {}, querySelector: () => el, querySelectorAll: () => [],
};
globalThis.OpenSeadragon = {};
globalThis.devicePixelRatio = 1;
const { Record, Drawing, validate } = await import("../web/marks.js");
const { Pane } = await import("../web/viewer.js");
const { marks, remove } = await import("../web/sidebar.js");
for (const n of [10000, 100000]) {
  const color = [255, 0, 0, 255];
  const items = Array.from({ length: n }, (_, i) => {
    const x = i % 500 * 500, y = Math.floor(i / 500) * 500;
    return { type: "A", tool: "矩形", color, location: [[x + 200, y + 200], [x, y]] };
  });
  const meta = {
    name: "test.svs", path: "test.svs", id: "test", rev: 0,
    width: 250000, height: n, doc: { items, cats: { A: color }, mpp: [1, 1] },
  };
  const rec = new Record(meta, () => {});
  const ms = {}, measure = (key, fn) => {
    const start = performance.now();
    fn();
    ms[key] = Math.round((performance.now() - start) * 100) / 100;
  };
  measure("roundtrip", () => assert.equal(validate(rec.export(), meta).items.length, n));
  let strokes = 0, zoom = 0.004;
  const ctx = new Proxy({ strokeRect() { strokes++; } }, {
    get: (obj, key) => obj[key] ?? (() => {}),
  });
  const app = {}, pane = app.active = {
    app, rec, meta, grid: {}, nav: document, root: document, points: [],
    ready: true, tool: 5, results: { layers: [], draw() {} },
    canvas: { clientWidth: 1000, clientHeight: 1000, getContext: () => ctx, setPointerCapture() {} },
    factor: () => zoom, center: () => [500 / zoom, 500 / zoom], world: (x,y) => [x,y],
    redraw() {},
  };
  pane.draw = new Drawing(pane);
  const render = () => { strokes = 0; Pane.prototype.render.call(pane); };
  measure("coldOverview", render);
  assert.equal(strokes, n);
  zoom = 1;
  measure("local", render);
  assert.equal(strokes, 9);
  rec.sel = n - 1;
  marks(app);
  assert.equal((el.innerHTML.match(/data-item=/g) || []).length, 100);
  assert.ok(el.innerHTML.includes('data-item="' + (n - 1) + '"'));
  const drafts = [];
  globalThis.fetch = async (_, { body }) => {
    const { rev, doc } = JSON.parse(body);
    drafts.push([rev, doc.items.length, doc.items[0].location[0][0]]);
    return { ok: true, json: () => ({ rev: rev + 1 }) };
  };
  rec.sel = 0;
  measure("deleteSync", () => remove(rec));
  assert.equal(rec.categoryCounts().get("A"), n - 1);
  render();
  assert.equal(strokes, 8);
  rec.undo();
  assert.equal(rec.categoryCounts().get("A"), n);
  rec.undo(true);
  rec.replaceItems(() => rec.items.push(rec.items[0]));
  pane.draw.start({ offsetX: 700, offsetY: 200, pointerId: 1 });
  assert.equal(rec.sel, n - 1);
  pane.draw.cancel();
  rec.change(() => { rec.items[0].location[0][0] = 800; });
  await rec.queue;
  assert.deepEqual(drafts, [[0,n-1,700],[1,n,200],[2,n-1,700],[3,n,700],[4,n,800]]);
  assert.equal(rec.pending, 0);
  console.log(n, "marks (ms)", ms);
}
