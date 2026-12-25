/** Dragging a study block on the Week view. A press that does not move stays an ordinary click. `onDrop` gets the
 *  pointer's x and the id of the draggable block it was released on, if any. */
export function dragBlock(e: React.PointerEvent<HTMLElement>, onDrop: (x: number, onto: string | undefined) => void) {
  if (e.button) return;
  const el = e.currentTarget;
  const { clientX: x0, clientY: y0 } = e;
  let moving = false;
  const move = (ev: PointerEvent) => {
    const dx = ev.clientX - x0;
    const dy = ev.clientY - y0;
    if (!moving) {
      if (Math.abs(dx) + Math.abs(dy) < 6) return;
      moving = true;
      // out of the way of elementFromPoint, so the block underneath can be found
      Object.assign(el.style, { pointerEvents: "none", zIndex: "60", opacity: "0.9", boxShadow: "0 8px 20px rgba(0,0,0,0.3)" });
    }
    el.style.transform = `translate(${dx}px, ${dy}px)`;
  };
  const stop = (ev: PointerEvent) => {
    window.removeEventListener("pointermove", move);
    window.removeEventListener("pointerup", stop);
    window.removeEventListener("pointercancel", stop);
    if (!moving) return;
    const onto = document.elementFromPoint(ev.clientX, ev.clientY)?.closest<HTMLElement>("[data-drag]")?.dataset.drag;
    Object.assign(el.style, { pointerEvents: "", zIndex: "", opacity: "", boxShadow: "", transform: "" });
    // the release also counts as a click on the block: swallow it, so the details do not open
    const swallow = (c: MouseEvent) => { c.stopPropagation(); c.preventDefault(); };
    window.addEventListener("click", swallow, { capture: true, once: true });
    setTimeout(() => window.removeEventListener("click", swallow, true), 0);
    if (ev.type === "pointerup") onDrop(ev.clientX, onto);
  };
  window.addEventListener("pointermove", move);
  window.addEventListener("pointerup", stop);
  window.addEventListener("pointercancel", stop);
}
