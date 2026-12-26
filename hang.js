// Where each painting hangs, where the visitor stands, and what the page asks for. No drawing, so it can be tested without a browser.
// Lengths are metres. The wall is the plane z = 0, the floor is y = 0, and `view` is the window's width / height.
export const EYE = 1.55, FOV = 42;
const HALF = Math.tan(FOV * Math.PI / 360); // half the height seen from 1 m away
const NORMAL_HEIGHT = 1.5, MAX_WIDTH = 3.2;
const EDGE = 0.45, LABEL = 0.34; // room for the frame and the slow sway; the number below each picture

export function size(work, real) {
  if (real && work.width_m && work.height_m) return [work.width_m, work.height_m];
  const aspect = work.aspect > 0 ? work.aspect : 1, width = Math.min(NORMAL_HEIGHT * aspect, MAX_WIDTH);
  return [width, width / aspect];
}

// Share the works over some rows, in order, so that the longest row is as short as possible.
function split(sizes, rows, gap) {
  let best = null;
  const length = part => part.reduce((sum, [w]) => sum + w + gap, -gap);
  (function cut(rest, left, parts, longest) {
    if (best && longest >= best.longest) return;
    if (left === 1) {
      const all = Math.max(longest, length(rest));
      if (!best || all < best.longest) best = { longest: all, parts: [...parts, rest] };
      return;
    }
    for (let n = 1; n <= rest.length - left + 1; n++) cut(rest.slice(n), left - 1, [...parts, rest.slice(0, n)], Math.max(longest, length(rest.slice(0, n))));
  })(sizes, rows, [], 0);
  return best.parts;
}

function plan(sizes, rows, gap, view, person) {
  const parts = split(sizes, rows, gap), spots = [];
  let bottom = 0.75, right = 0; // the lowest row starts here, unless a single row can hang at eye level
  for (const part of [...parts].reverse()) {
    const tallest = Math.max(...part.map(([, h]) => h)), middle = rows === 1 ? Math.max(EYE, tallest / 2 + 0.45) : bottom + tallest / 2;
    let x = -(part.reduce((sum, [w]) => sum + w + gap, -gap)) / 2;
    right = Math.max(right, -x);
    spots.unshift(...part.map(([w, h]) => { const spot = { x: x + w / 2, y: middle, w, h }; x += w + gap; return spot; }));
    bottom = middle + tallest / 2 + 0.2 + LABEL;
  }
  const left = person ? right + 1.3 : right, top = Math.max(...spots.map(s => s.y + s.h / 2), person ? 1.8 : 0) + EDGE, low = -0.35;
  const width = left + right + 2 * EDGE, height = top - low;
  return { spots, person: -right - 0.8, stand: { x: (right - left) / 2, y: (top + low) / 2, z: Math.max(width / view, height) / 2 / HALF + 0.1 } };
}

// One row tells a story best. A narrow window gets two or three when that brings the pictures closer.
export function hang(works, view, real) {
  const sizes = works.map(w => size(w, real)), gap = real ? 0.6 : 0.7;
  if (!sizes.length) return { spots: [], person: 0, stand: { x: 0, y: EYE, z: 6 } };
  const rows = real || view > 1.1 ? [1] : [1, 2, 3].filter(r => r <= sizes.length);
  return rows.map(r => plan(sizes, r, gap, view, real)).reduce((a, b) => b.stand.z < a.stand.z ? b : a);
}

// How wide the frame is on each side. A tiny picture gets a thin one.
export const rim = height => Math.min(0.06, 0.008 + height * 0.035);

// The photo and the measured size can differ a little. The photo keeps its own shape inside the measured space.
export function photo(w, h, aspect) {
  const width = Math.min(w, h * (aspect > 0 ? aspect : w / h));
  return [width, aspect > 0 ? width / aspect : h];
}

// What the page asks for, in the address: #id=…&rev=…&real=…&focus=…&step=…
// Its focus counts only when a button was just pressed. Otherwise the visitor stays put, or steps back for another exhibition.
export function read(hash, was) {
  const p = new URLSearchParams(hash.slice(1)), want = { id: p.get('id'), rev: p.get('rev'), real: p.get('real') === 'true', step: p.get('step') };
  want.focus = want.step !== was.step ? p.get('focus') : want.id === was.id ? was.focus : null;
  return want;
}

// Another tab may have opened something else for a moment. Only the exhibition that the page asked for may hang here.
export const asked = (room, want) => want.id === null || ((room.id || '') === want.id && (!room.id || String(room.revision) === want.rev));

// Close enough to fill the window, with space below for the caption.
export function closeUp(spot, view) {
  const w = spot.w + 2 * rim(spot.h), h = spot.h + 2 * rim(spot.h);
  return { x: spot.x, y: spot.y - h * 0.05, z: Math.max(h * 1.3, w * 1.15 / view) / 2 / HALF + 0.06 };
}

// How far the camera must see. A wall of very large works is looked at from hundreds of metres away.
export const far = z => Math.max(500, z * 3);

// A busy browser may send several reports at once, oldest first. Only the last one is true now.
export const inView = reports => reports[reports.length - 1].isIntersecting;
