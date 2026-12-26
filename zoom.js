// How a painting moves while it is looked at closely. `s` is 1 when all of it is in view; x and y move its middle away from the middle of the window.

// The largest size at which all of the painting fits.
export function fit(view, shape) {
  const w = Math.min(view.w, view.h * shape);
  return { w, h: w / shape };
}

// How close one may go: until the picture has no more detail to show, and at least three times.
export const most = (size, pixels) => Math.min(16, Math.max(3, 1.5 * pixels / Math.max(size.w, size.h)));

// The painting never leaves the window, and stays in the middle when it is smaller.
export function keep(at, size, view, limit) {
  const s = Math.min(limit, Math.max(1, at.s)), hold = (v, room) => Math.min(room, Math.max(-room, v)) || 0;
  return { s, x: hold(at.x, Math.max(0, (size.w * s - view.w) / 2)), y: hold(at.y, Math.max(0, (size.h * s - view.h) / 2)) };
}

// Go closer or further while the point under the pointer stays where it is. The point is counted from the middle of the window.
export function toward(at, s, point, size, view, limit) {
  const to = Math.min(limit, Math.max(1, s)), k = to / at.s;
  return keep({ s: to, x: point.x - (point.x - at.x) * k, y: point.y - (point.y - at.y) * k }, size, view, limit);
}
