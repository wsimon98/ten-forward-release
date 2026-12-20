// Effects a scene can switch on by name ("effects": ["snow", "snowball-kids"]). Each one draws on a small
// 480 x 270 canvas that the browser scales up without smoothing, so everything it draws looks like pixel art.
// An effect is a function (c, t, env): c = the canvas context, t = seconds since the page opened,
// env = { card: true while a card slide is up, box: [left, top, right, bottom] of that card on this canvas }.
(() => {
  const R = Math.random;
  const rect = (c, x, y, w, h, k) => { c.fillStyle = k; c.fillRect(Math.round(x), Math.round(y), w, h); };
  const FX = {};

  // ---- snow: flakes drift down the whole screen and step around a card so the words stay readable ----
  const flakes = Array.from({ length: 150 }, () => [R() * 480, R() * 270, 5 + R() * 15, R() * 6]);
  FX.snow = (c, t, env) => {
    const b = env.card ? env.box : null;
    for (const [x, y, s, p] of flakes) {
      const X = (x + 12 * Math.sin(t * .62 + p) + 480) % 480, Y = (y + s * t) % 270;
      if (b && X > b[0] && X < b[2] && Y > b[1] && Y < b[3]) continue;
      c.globalAlpha = s / 24; rect(c, X, Y, s > 16 ? 2 : 1, s > 16 ? 2 : 1, "white"); c.globalAlpha = 1;
    }
  };

  // ---- snowball kids: while a card is up, a snowy ground, four little trees and two kids throwing snowballs ----
  const kid = ["    ww", "   hhhh", "  hhhhhh", " hhhhhhhh", " wwwwwwww", "  bppppb", "  bppbpp", "   pppp", "  ssssss", " hhhwhhhh", " whhwhhhw", " bhhwhhhb", "  hhhhhh", "  dd  dd", "  bb  bb", " bbb  bbb"];
  function child(c, x, flip, throwing, t) {
    c.save(); c.translate(x, 256); c.scale(flip ? -2 : 2, 2);
    const pal = { w: "#fffaf4", h: flip ? "#18bcae" : "#f34252", s: "#ffcf4f", p: "#ffbc88", b: "#261830", d: "#46406b" };
    kid.forEach((row, y) => [...row].forEach((s, i) => { if (pal[s]) rect(c, i, y - 16 + (y < 13 && Math.sin(t * 5) > 0 ? -1 : 0), 1, 1, pal[s]); }));
    if (throwing) { rect(c, 8, -8, 3, 2, pal.h); rect(c, 10, -9, 2, 2, pal.s); }
    c.restore();
  }
  FX["snowball-kids"] = (c, t, env) => {
    if (!env.card) return;
    for (let x = 0; x < 480; x += 3) { const y = 255 + Math.round(2 * Math.sin(x * .07)); rect(c, x, y, 3, 22, "#b3d8ff"); rect(c, x, y, 3, 5, "#fff"); }
    for (const x of [9, 26, 454, 471]) {
      const h = x === 9 || x === 471 ? 54 : 35;
      for (let j = 0; j < h; j += 2) { const w = 1 + Math.floor(j % (h / 3) * .45 + j * .17); rect(c, x - w, 256 - h + j, w * 2, 2, j % (h / 3) < 5 ? "#efffff" : "#086456"); rect(c, x - w, 256 - h + j, w, 2, j % (h / 3) < 5 ? "#fff" : "#159578"); }
      rect(c, x - 1, 254 - h, 3, 4, "#ffd35c");
    }
    const u = t % 3 / 3, back = t % 6 >= 3;
    child(c, 48, false, back ? u > .86 : u < .18, t); child(c, 432, true, back ? u < .18 : u > .86, t);
    const a = Math.min(1, u * 1.33), x = 69 + 342 * (back ? 1 - a : a), y = 238 - 24 * a * (1 - a);
    if (u < .75) { rect(c, x - 3, y - 2, 6, 5, "#b2dbff"); rect(c, x - 2, y - 3, 4, 5, "white"); }
    else for (let i = 0; i < 9; i++) rect(c, x + Math.cos(i * 5) * (u - .75) * 74, 238 - (u - .75) * i * 18, 2, 2, "white");
  };

  // ---- fireflies: slow warm dots for a summer evening ----
  const bugs = Array.from({ length: 26 }, () => [R() * 480, 60 + R() * 200, R() * 6, .2 + R() * .5]);
  FX.fireflies = (c, t) => {
    for (const [x, y, p, v] of bugs) {
      const X = (x + 30 * Math.sin(t * v + p) + 480) % 480, Y = y + 18 * Math.sin(t * v * .7 + p * 2);
      c.globalAlpha = Math.max(0, Math.sin(t * 1.3 + p * 3)) * .9; rect(c, X, Y, 2, 2, "#f8ff9a"); c.globalAlpha = 1;
    }
  };

  // ---- leaves: a few falling autumn leaves ----
  const leaves = Array.from({ length: 34 }, () => [R() * 480, R() * 270, 9 + R() * 12, R() * 6, ["#e0762a", "#c8482a", "#e6b23a", "#8f3a1e"][Math.floor(R() * 4)]]);
  FX.leaves = (c, t, env) => {
    const b = env.card ? env.box : null;
    for (const [x, y, s, p, k] of leaves) {
      const X = (x + 26 * Math.sin(t * .5 + p) + t * 6) % 480, Y = (y + s * t) % 270;
      if (b && X > b[0] && X < b[2] && Y > b[1] && Y < b[3]) continue;
      rect(c, X, Y, 3, 2, k); rect(c, X + 1, Y + 1, 2, 2, k);
    }
  };

  window.SCREEN_FX = FX;
})();
