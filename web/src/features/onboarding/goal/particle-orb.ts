/** A small particle orb on a 2D canvas: swirls where `anchor` sits, and bursts across the canvas on `burst()`. */
const COLOURS = ["#4A43E0", "#7C4DFF", "#D9509C", "#FF8A4C"];
const COUNT = 2800;
const BURST_MS = 1600;

export function particleOrb(canvas: HTMLCanvasElement, anchor: HTMLElement) {
  const ctx = canvas.getContext("2d");
  if (!ctx) return { burst: () => {}, destroy: () => {} };
  const still = window.matchMedia("(prefers-reduced-motion: reduce)").matches;

  // Points on and just inside a sphere (golden-angle spiral), grouped by colour so each frame changes fill 4 times.
  const groups = COLOURS.map((_, g) => {
    const points: { x: number; y: number; z: number; seed: number }[] = [];
    for (let i = g; i < COUNT; i += COLOURS.length) {
      // the colour follows the height, with some mixing at the edges
      const y = Math.max(-1, Math.min(1, -1 + (2 * (g + Math.random() * 1.6 - 0.3)) / COLOURS.length));
      const ring = Math.sqrt(1 - y * y);
      const angle = i * 2.399963;
      const depth = Math.random() < 0.75 ? 1 : 0.55 + Math.random() * 0.45;
      points.push({ x: Math.cos(angle) * ring * depth, y: y * depth, z: Math.sin(angle) * ring * depth, seed: Math.random() });
    }
    return points;
  });

  let width = 0, height = 0, cx = 0, cy = 0, radius = 0;
  let frame = 0, burstAt = 0, visible = true;

  function draw(now: number) {
    const t = still ? 0 : now / 1000;
    const p = burstAt ? Math.min(1, (now - burstAt) / BURST_MS) : 0;
    const out = 1 - Math.pow(1 - p, 3);
    const reach = Math.hypot(width, height);
    ctx!.clearRect(0, 0, width, height);
    groups.forEach((points, g) => {
      ctx!.fillStyle = COLOURS[g];
      ctx!.globalAlpha = 0.8 * (1 - p * p * 0.6);
      for (const q of points) {
        // upper and lower bands turn at different speeds, which reads as a swirl
        const a = t * (0.35 + 0.25 * q.y) + Math.sin(t * 0.7 + q.seed * 6.28) * 0.08;
        const x = q.x * Math.cos(a) - q.z * Math.sin(a);
        const z = q.x * Math.sin(a) + q.z * Math.cos(a);
        const swell = 1 + 0.07 * Math.sin(t * 1.4 + q.y * 4 + q.seed * 2);
        let px = x * radius * swell;
        let py = q.y * radius * swell;
        if (p) {
          const length = Math.hypot(px, py) || 1;
          const far = out * reach * (0.15 + q.seed * 0.85);
          px += (px / length) * far;
          py += (py / length) * far;
        }
        const size = (1 + (z + 1) * 0.55) * (1 + out * q.seed * 2.5);
        ctx!.fillRect(cx + px, cy + py, size, size);
      }
    });
  }

  function loop(now: number) {
    draw(now);
    frame = requestAnimationFrame(loop);
  }

  function run() {
    cancelAnimationFrame(frame);
    if (still) draw(0);
    else if (visible && !document.hidden) frame = requestAnimationFrame(loop);
  }

  function place() {
    const card = canvas.getBoundingClientRect();
    const box = anchor.getBoundingClientRect();
    if (!card.width || !card.height) return;
    const ratio = Math.min(window.devicePixelRatio || 1, 2);
    width = canvas.clientWidth;
    height = canvas.clientHeight;
    // reallocate only on a real size change: this also runs while the goal name animates in
    if (canvas.width !== Math.floor(width * ratio) || canvas.height !== Math.floor(height * ratio)) {
      canvas.width = width * ratio;
      canvas.height = height * ratio;
      ctx!.setTransform(ratio, 0, 0, ratio, 0, 0);
    }
    // ratios of the on-screen boxes, so a CSS zoom on an ancestor does not shift the orb
    const scale = width / card.width;
    cx = (box.left + box.width / 2 - card.left) * scale;
    cy = (box.top + box.height / 2 - card.top) * scale;
    radius = box.width * scale * 0.42;
    run();
  }

  const sized = new ResizeObserver(place);
  sized.observe(canvas);
  // the goal below it can grow once loaded, which moves the anchor without resizing it
  for (const el of anchor.parentElement?.children ?? []) sized.observe(el);
  const seen = new IntersectionObserver(([entry]) => { visible = entry.isIntersecting; run(); });
  seen.observe(canvas);
  document.addEventListener("visibilitychange", run);

  return {
    burst() {
      burstAt = performance.now();
      run();
    },
    destroy() {
      cancelAnimationFrame(frame);
      sized.disconnect();
      seen.disconnect();
      document.removeEventListener("visibilitychange", run);
    },
  };
}
