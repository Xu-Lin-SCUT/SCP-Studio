const frame = () => new Promise((r) => requestAnimationFrame(r));
const rnd = (n) => Math.round(n * 10) / 10;
async function waitFor(p, condition) {
  const limit = performance.now() + 30000;
  while (!condition()) {
    if (performance.now() > limit) throw Error("图块加载超时");
    await frame();
  }
}
const loaded = (p) => p.ready && p.v.world.getItemAt(0)?.getFullyLoaded();
export async function benchmark(p, real = false) {
  const viewport = p.center(),
    zoom = p.factor(),
    n = 150;
  const frames = [];
  let prev = await frame();
  for (let i = 1; i <= n; i++) {
    const s = i / n;
    p.goto(
      [
        p.meta.width / 2 +
          Math.sin(s * 6.28) * Math.min(real ? 700 : 1800, p.meta.width * 0.2),
        real ? 92416 : p.meta.height / 2,
      ],
      (real ? 1 : 0.5) + s * 0.6,
    );
    const t = await frame();
    frames.push(t - prev);
    prev = t;
  }
  const settle = performance.now();
  await frame();
  await frame();
  await waitFor(p, () => loaded(p));
  const sharp = rnd(performance.now() - settle);
  p.goto(viewport, zoom);
  p.changed();
  return {
    fps: rnd((1000 * n) / frames.reduce((a, b) => a + b)),
    p95: rnd(frames.sort((a, b) => a - b)[Math.floor(n * 0.95)]),
    slow: frames.filter((t) => t > 50).length,
    settleMs: sharp,
  };
}
export async function run(app, start) {
  const p = app.active;
  await waitFor(p, () => loaded(p));
  const initial = rnd(performance.now() - start);
  const s = performance.now();
  const real = p.meta.name === "Hamamatsu-1.ndpi";
  p.goto(real ? [94080, 92416] : [p.meta.width - 700, p.meta.height - 500], 1);
  await frame();
  await frame();
  await waitFor(p, () => loaded(p));
  const corner = rnd(performance.now() - s);
  const perf = await benchmark(p, real);
  await frame();
  await frame();
  await waitFor(p, () => loaded(p));
  await new Promise((r) => setTimeout(r, 300));
  const backend = await (await fetch("/api/health")).json();
  const base = p.root.querySelector(".viewer canvas");
  return {
    file: p.meta.name,
    failedTiles: p.failedTiles,
    target: real ? [94080, 92416] : [p.meta.width - 700, p.meta.height - 500],
    bytes: p.meta.size,
    initial,
    corner,
    ...perf,
    backend,
    width: base.width,
    height: base.height,
    innerWidth,
    innerHeight,
    dpr: devicePixelRatio,
  };
}
