// Small pieces used all over the page.
import { useEffect, useLayoutEffect, useRef, useState, type ButtonHTMLAttributes, type ReactNode, type RefObject, type TouchEvent } from "react";
import { labels, type Menu, type Thread } from "./api";
import { ago, duration } from "./format";
import { back, leave, set, status, step, use, wide, zoom } from "./store";
import { record } from "./voice";

const PATHS = {
  plus: "M5 12h14M12 5v14", more: "M5 12h.01M12 12h.01M19 12h.01", close: "M18 6 6 18M6 6l12 12", back: "m15 18-6-6 6-6",
  right: "m9 18 6-6-6-6", down: "m6 9 6 6 6-6", check: "M20 6 9 17l-5-5", up: "m5 12 7-7 7 7M12 19V5", stop: "M8 8h8v8H8z",
  split: "M4 5h16v14H4zM12 5v14", zoom: "M15 4h5v5M9 20H4v-5M20 4l-6 6M4 20l6-6", keys: "M3 6h18v12H3zM7 10h.01M11 10h.01M15 10h.01M8 14h8",
  image: "M5 5h14a2 2 0 0 1 2 2v10a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V7a2 2 0 0 1 2-2zM8.5 10h.01m-4.5 7 5-4 4 3 3-2 4 3",
  mic: "M12 3a3 3 0 0 0-3 3v5a3 3 0 0 0 6 0V6a3 3 0 0 0-3-3zM5 11a7 7 0 0 0 14 0M12 18v3",
};
export const Icon = ({ name }: { name: keyof typeof PATHS }) => <svg className={"icon " + name} viewBox="0 0 24 24" aria-hidden="true"><path d={PATHS[name]} /></svg>;
export const Html = ({ html, className }: { html: string; className?: string }) => <div className={className} dangerouslySetInnerHTML={{ __html: html }} />;

/** A button that stays disabled until what it started is over, so a second tap can't start it twice. */
export function Act({ run, ...props }: { run: () => Promise<unknown> } & ButtonHTMLAttributes<HTMLButtonElement>) {
  const [busy, setBusy] = useState(false);
  return <button type="button" {...props} disabled={busy || props.disabled} onClick={async () => { setBusy(true); try { await run(); } finally { setBusy(false); } }} />;
}

/** Hold to talk. `begin` runs once the mic is open, `partial` as words are heard, and `done` with the sound on
    release: null if you let go before there was anything to hear. */
export function Hold({ mic, begin, partial, done, ...props }: {
  mic: () => Promise<MediaStream | null>; begin: () => void; partial: (text: string) => void; done: (sound: Blob | null) => void;
} & ButtonHTMLAttributes<HTMLButtonElement>) {
  const held = useRef(false), rec = useRef<MediaRecorder | null>(null), [talking, setTalking] = useState(false);
  const press = async () => {
    held.current = true;
    const m = await mic();
    if (!m) return;
    if (!held.current) return done(null);  // the first press asks for the mic, and you've let go to answer
    begin(); setTalking(true);
    rec.current = record(m, partial, done);
  };
  const release = () => { held.current = false; if (rec.current?.state === "recording") rec.current.stop(); setTalking(false); };
  return <button type="button" {...props} className={talking ? "rec" : ""} onPointerDown={(e) => { e.preventDefault(); press(); }} onPointerUp={release} onPointerCancel={release} onPointerLeave={release} />;
}

const WORDS = { needs: "Asks you", working: "Working", review: "Review", finished: "Done", ended: "Ended", idle: "Idle" };
/** How a thread is doing, in a word at the end of its row: when it was last active if nothing else is worth saying. */
export function State({ t }: { t: Thread }) {
  const s = status(t);
  return <span className={"state " + s}>{s === "idle" && t.active ? ago(t.active) : <>{s === "finished" && <Icon name="check" />}{WORDS[s]}</>}
    {s === "working" && t.started && <Elapsed since={t.started} />}</span>;
}
export function Elapsed({ since }: { since: string }) {
  const [now, setNow] = useState(Date.now);
  useEffect(() => {
    const id = setInterval(() => setNow(Date.now()), 1000);
    return () => clearInterval(id);
  }, []);
  const start = Date.parse(since);
  return Number.isFinite(start) ? <span aria-live="off">{duration(now - start)}</span> : null;
}
export const Dot = ({ s }: { s: string }) => <span className={"dot " + s} role="img" aria-label={WORDS[s as keyof typeof WORDS] ?? s} />;
export const modelInfo = (t: Thread) => [t.model, t.effort && t.effort + " effort"].filter(Boolean).join(" · ");
export const Name = ({ t }: { t: Thread }) => <>{t.role && <span className={t.meta ? "role meta" : "role"}>{t.role} </span>}{t.provider && t.provider !== "claude" && <span className="role">{labels[t.provider]} </span>}{t.title}</>;

/** Claude's question with its options as buttons. A checklist's options tick; `Submit` sends them. */
export function Question({ menu, pick, tick, other, submit }: {
  menu: Menu; pick: (n: string) => Promise<unknown>; other: (o: { n: string; multi: boolean }) => void;
  tick?: (n: string) => Promise<unknown>; submit?: () => Promise<unknown>;
}) {
  const held = (p: Promise<unknown>) => Promise.all([p, new Promise((r) => setTimeout(r, 1500))]);  // shows the tap landed; Claude's menu moves on a poll later
  return <>
    <div className="q">{menu.text}</div>
    {menu.text.split("\n").length > 9 && <div className="dim">{menu.text.split("\n").length} lines. Scroll to read them all.</div>}
    {!menu.whole && <div className="dim">Only part of this question fits on Claude's screen.</div>}
    <div className="opts">
      {menu.options.map((o, i) => o.other ? <button key={o.n} onClick={() => other({ n: o.n, multi: o.checked !== null })}>{o.label}</button>
        : o.checked === null ? <Act key={o.n} data-pick={o.n} className={/^no\b/i.test(o.label) ? "deny" : i === 0 ? "go" : ""} run={() => held(pick(o.n))}>{o.label}</Act>
        : <Act key={o.n} className={"tick" + (o.checked ? " on" : "")} aria-pressed={o.checked} run={() => held(tick!(o.n))}><span>{o.checked && <Icon name="check" />}</span>{o.label}</Act>)}
      {menu.submit && <Act className="go" run={() => held(submit!())}>{menu.submit}</Act>}
    </div>
  </>;
}

/** A pane's top line. A phone has ‹ and ⋯, a computer has zoom and close. */
export function Head({ k, crumb, title, children }: { k: string; crumb?: string; title: ReactNode; children?: ReactNode }) {
  return <header>
    <button className="back narrowonly" aria-label="Threads" onClick={back}><Icon name="back" /></button>
    <div className="name"><b>{title}</b>{crumb && <span className="crumb">{crumb}</span>}</div>
    {children}
    <button className="narrowonly" aria-label="Settings" onClick={() => set({ sheet: "settings" })}><Icon name="more" /></button>
    <button className="wideonly" title="Zoom (C-a z)" aria-label="Zoom" onClick={() => zoom(k)}><Icon name="zoom" /></button>
    <button className="wideonly" title="Close (C-a x)" aria-label="Close" onClick={() => leave(k)}><Icon name="close" /></button>
  </header>;
}

export function Sheet({ name, title, children }: { name: "new" | "settings"; title: string; children: ReactNode }) {
  const open = use((s) => s.sheet === name), ref = useRef<HTMLDialogElement>(null);
  useEffect(() => { open ? ref.current!.showModal() : ref.current!.close(); }, [open]);
  return <dialog ref={ref} aria-label={title} onClose={() => { if (open) set({ sheet: null }); }} onClick={(e) => { if (e.target === ref.current) set({ sheet: null }); }}>
    <h2>{title}</h2>{open && children}
  </dialog>;
}

/** Runs `tick` again and again while its pane is on screen; the function it returns runs it at once. */
export function usePoll(tick: () => Promise<unknown>, ms: number, pane: RefObject<HTMLElement | null>, again: unknown) {
  const latest = useRef(tick), kick = useRef(async () => {});
  latest.current = tick;
  useEffect(() => {
    let run = 0, timer = 0;
    const loop = async () => {
      const my = ++run;
      clearTimeout(timer);
      if (!document.hidden && pane.current?.offsetParent) try { await latest.current(); } catch { /* the next round's try */ }
      if (my === run) timer = window.setTimeout(loop, ms);
    };
    kick.current = loop; loop();
    document.addEventListener("visibilitychange", loop);
    return () => { run = -1; clearTimeout(timer); document.removeEventListener("visibilitychange", loop); };
  }, [ms, again, pane]);
  return () => kick.current();
}

/** Keeps a box at its end as things arrive, until you scroll up to read; scrolling back down pins it again. */
export function useStick<E extends HTMLElement>(changes: unknown[]) {
  const ref = useRef<E>(null), pinned = useRef(true);
  const end = () => { const e = ref.current; if (e && pinned.current) { e.scrollTop = e.scrollHeight; e.scrollLeft = 0; } };
  useLayoutEffect(() => { end(); requestAnimationFrame(end); }, changes);  // twice: Safari lays out late
  useEffect(() => { const o = new ResizeObserver(end); o.observe(ref.current!); return () => o.disconnect(); }, []);
  return { ref, onScroll: () => { const e = ref.current!; pinned.current = e.scrollHeight - e.scrollTop - e.clientHeight < 60; } };
}

/** Swipe left or right to move round the sessions. With `page` (the terminal), swiping down or up from that
    edge pages Claude Code's own history: it runs full-screen, so tmux keeps none. The edge is judged when the
    finger lands, because on iPhone the box is still bouncing when it lifts. */
export function useSwipe(page?: (key: "PPage" | "NPage") => void, move = step) {
  const from = useRef<{ x: number; y: number; left: number; atTop: boolean; atEnd: boolean } | null>(null);
  return {
    onTouchStart(e: TouchEvent<HTMLElement>) {
      const t = e.touches[0], b = e.currentTarget;
      const reading = (e.target as Element).closest(".md pre, .md table");  // these scroll sideways themselves
      from.current = reading ? null : { x: t.clientX, y: t.clientY, left: b.scrollLeft, atTop: b.scrollTop <= 1, atEnd: b.scrollHeight - b.scrollTop - b.clientHeight <= 2 };
    },
    onTouchEnd(e: TouchEvent<HTMLElement>) {
      const s = from.current, t = e.changedTouches[0];
      from.current = null;
      if (!s) return;
      const dx = t.clientX - s.x, dy = t.clientY - s.y;
      if (page && Math.abs(dy) >= 50 && Math.abs(dy) > 2 * Math.abs(dx) && (dy > 0 ? s.atTop : s.atEnd)) return page(dy > 0 ? "PPage" : "NPage");
      if (wide() || Math.abs(dx) < 70 || Math.abs(dx) < 2 * Math.abs(dy)) return;  // a tap, or a scroll up or down
      if (Math.abs(e.currentTarget.scrollLeft - s.left) > 2) return;  // that was reading, not switching
      move(dx < 0 ? 1 : -1);
    },
  };
}
