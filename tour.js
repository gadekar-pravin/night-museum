// The "How it works" page. Prefab draws every step; this file only presses its step buttons while the visitor scrolls,
// and scrolls to the text when the visitor presses a button. Without it, the buttons still work.
const all = (css) => [...document.querySelectorAll(css)];
const shown = () => all('.nm-dotted').findIndex((b) => b.classList.contains('nm-here'));
const calm = matchMedia('(prefers-reduced-motion: reduce)');
let heading = -1, late = 0, soon = 0, queued = false;  // the step that a button is scrolling to, and the timers around it

// page.css decides where the picture is: beside the text, above it and in the way, or above it and scrolling along
function room() {
  const stage = document.querySelector('.nm-stage'), box = stage.getBoundingClientRect();
  const beside = getComputedStyle(document.querySelector('.nm-tour')).gridTemplateColumns.split(' ').length > 1;
  return { beside, covers: !beside && getComputedStyle(stage).position === 'sticky' ? box.height : 0, bottom: beside ? 0 : Math.max(box.bottom, 0) };
}
const middle = (top) => (top + innerHeight) / 2;

function follow() {
  queued = false;
  const beats = all('.nm-beat');
  if (!beats.length) return;
  all('.nm-count').forEach((c) => c.setAttribute('role', 'status'));  // a screen reader finishes its sentence before it says the new step
  const { beside, bottom } = room(), y = beside ? innerHeight * 0.55 : middle(Math.min(bottom, innerHeight - 80));
  const now = beats.findLastIndex((b) => b.getBoundingClientRect().top <= y);
  if (heading >= 0 && now !== heading) return;  // still on the way
  if (now >= 0 && now !== shown()) all('.nm-dotted')[now].click();
}
const ask = () => { if (!queued) { queued = true; requestAnimationFrame(follow); } };

function arrive() {  // or the visitor took over
  clearTimeout(late);
  clearTimeout(soon);
  if (heading >= 0) { heading = -1; ask(); }
}

function go(step) {
  const beat = all('.nm-beat')[step];
  if (!beat) return arrive();
  const first = beat.firstElementChild.getBoundingClientRect(), last = beat.lastElementChild.getBoundingClientRect();
  const { beside, covers } = room();
  const centred = (first.top + last.bottom) / 2 - (beside ? innerHeight * 0.55 : middle(covers));
  heading = step;
  clearTimeout(late);
  late = setTimeout(arrive, 1500);
  scrollBy({ top: Math.min(centred, first.top - covers - 20), behavior: calm.matches ? 'auto' : 'smooth' });  // a long text starts at its top
}

addEventListener('scroll', ask, { passive: true });
addEventListener('scrollend', () => { if (heading !== Infinity) arrive(); });  // the end of an earlier scroll must not cancel a newer press
addEventListener('resize', ask);
for (const kind of ['wheel', 'touchmove']) addEventListener(kind, arrive, { passive: true });
addEventListener('keydown', (e) => { if (['PageDown', 'PageUp', 'ArrowDown', 'ArrowUp', 'Home', 'End'].includes(e.key)) arrive(); });
function pressed() {
  clearTimeout(soon);
  clearTimeout(late);
  heading = Infinity;  // follow waits until go sets the step
  soon = setTimeout(() => go(shown()), 60);  // after Prefab has changed the step
}
addEventListener('click', (e) => { if (e.isTrusted && e.target.closest?.('.nm-play button')) pressed(); });
addEventListener('keydown', (e) => {  // Prefab's own shortcuts change the step
  if (['ArrowLeft', 'ArrowRight'].includes(e.key) && !e.altKey && !e.ctrlKey && !e.metaKey && !e.shiftKey) pressed();
});
