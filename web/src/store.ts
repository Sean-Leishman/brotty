// Everything more than one part of the page needs, and what changes it.
import { useSyncExternalStore } from "react";
import { flushSync } from "react-dom";
import { get, post, labels, type Missing, type Usage, type Provider, type Agent, type Card, type Group, type Menu, type Need, type Project, type Thread } from "./api";

export const DESKS = "Own desktops";
export type View = "chat" | "term" | "diff";
export type Attachment = { paths: string[]; url: string; badge?: string };
export type Draft = { text: string; att: Attachment[] };
export type Pending = { key: string; text: string; at: number };
export type Approval = { id: string; who: string; action: string; summary: string };
export type Check = { name: string; ok: boolean; fix: string };
type Entry = { t: Thread; g: Group; boss: Thread | null };

// A key names what a pane shows: "sock/n" a session, "a:id" an agent, "p:name" a project's notes, "learn" the lesson,
// "f:session:message" a conversation found by search.
type State = {
  offline: string[]; usage: Usage[]; missing: Missing[]; available: Provider[]; groups: Group[]; needs: Need[]; agents: Agent[]; projects: Project[]; index: Map<string, Entry>; cards: Map<string, Card>;
  can: { desktops: boolean; voice: boolean; lessons: boolean };  // what this server has; the rest isn't shown
  keepS: number; full: boolean; find: string;
  opened: string[]; focus: string | null; zoomed: boolean; slide: number;
  answered: Record<string, { what: string; at: number }>;  // questions you've just answered, hidden until Claude's screen moves on
  drafts: Record<string, Draft>; pending: Pending[];       // pending: sent here, not yet in Claude's queue or transcript
  other: Record<string, { n: string; multi: boolean } | null>;  // "Type something else": the message box answers the question
  folded: string[]; view: View; mode: "voice" | "text"; csize: number; tsize: number; wrap: boolean; keys: boolean; scheme: string;
  sheet: "new" | "settings" | null; toast: string; prefix: boolean; picking: boolean; lost: boolean;
  checks: Check[]; approvals: Approval[];
};

const kept = (k: string) => localStorage.getItem("brotty-" + k);
const list = (k: string): string[] => { try { return JSON.parse(kept(k) || "[]"); } catch { return []; } };
let state: State = {
  offline: [], usage: [], missing: [], available: [], groups: [], needs: [], agents: [], projects: [], index: new Map(), cards: new Map(), keepS: 86400, full: false, find: "", can: { desktops: false, voice: false, lessons: false },
  opened: [], focus: null, zoomed: false, slide: 0, answered: {}, drafts: {}, pending: [], other: {},
  folded: list("fold"), view: kept("tview") === "term" ? "term" : "chat", mode: kept("mode") === "text" ? "text" : "voice",
  csize: Number(kept("csize")) || 0.9, tsize: Number(kept("tsize")) || 0.6, wrap: kept("twrap") === "1", keys: kept("keys") === "1", scheme: document.documentElement.dataset.scheme!,
  sheet: null, toast: "", prefix: false, picking: false, lost: false, checks: [], approvals: [],
};
const subs = new Set<() => void>();
const subscribe = (f: () => void) => { subs.add(f); return () => { subs.delete(f); }; };
export const now = () => state;
export function set(patch: Partial<State>) { state = { ...state, ...patch }; subs.forEach((f) => f()); }
export function use<T>(pick: (s: State) => T): T { return useSyncExternalStore(subscribe, () => pick(state)); }

const big = matchMedia("(min-width: 900px)");
export const wide = () => big.matches;
export const useWide = () => useSyncExternalStore((f) => { big.addEventListener("change", f); return () => big.removeEventListener("change", f); }, wide);

/** A choice remembered on this device. */
export function prefer(patch: Partial<Pick<State, "folded" | "view" | "mode" | "csize" | "tsize" | "wrap" | "keys" | "scheme">>) {
  const names = { folded: "fold", view: "tview", wrap: "twrap" } as Record<string, string>;
  for (const [k, v] of Object.entries(patch))
    localStorage.setItem("brotty-" + (names[k] ?? k), Array.isArray(v) ? JSON.stringify(v) : typeof v === "boolean" ? (v ? "1" : "0") : String(v));
  set(patch);
}

let toastTimer = 0;
export function toast(text: string) { set({ toast: text }); clearTimeout(toastTimer); toastTimer = window.setTimeout(() => set({ toast: "" }), 5000); }

// ---------- threads: project → orchestrator → lanes ----------
// /threads nests every session and board card; agents on their own desktops are added as one more group.
export async function load() {
  let d: { offline: string[]; missing: Missing[]; usage: Usage[]; available: Provider[]; groups: Group[]; needs: (Omit<Need, "key"> & { sock?: string; n?: string })[] }, a: { agents: Agent[]; keep_s: number; running: number; max: number; can: State["can"] };
  try { [d, a] = await Promise.all([get<typeof d>("/threads"), get<typeof a>("/agents")]); } catch { return; }
  const groups: Group[] = [...d.groups, ...(a.can.desktops ? [{ name: DESKS, cards: [], threads: a.agents.map((x) => ({ key: "a:" + x.id, title: x.name, agent: x, kids: [], cards: [],
    state: ({ running: "working", waiting: "needs you" } as Record<string, string>)[x.state] ?? x.state })) }] : [])];
  const index: State["index"] = new Map(), cards: State["cards"] = new Map();
  for (const g of groups) {
    for (const boss of g.threads) for (const t of [boss, ...boss.kids]) {
      t.key ||= t.lesson ? "learn" : `${t.sock}/${t.n}`;
      index.set(t.key, { t, g, boss: t === boss ? null : boss });
      if (t.card) cards.set(t.card.id, t.card);
      t.cards.forEach((c) => cards.set(c.id, c));
    }
    g.cards.forEach((c) => cards.set(c.id, c));
  }
  const needs: Need[] = [...a.agents.filter((x) => x.state === "waiting").map((x) => ({ kind: "question" as const, group: DESKS, key: "a:" + x.id })),
    ...d.needs.map((x) => ({ ...x, key: !x.n ? null : index.has(`${x.sock}/${x.n}`) ? `${x.sock}/${x.n}` : "learn" }))];
  set({ offline: d.offline ?? [], usage: d.usage, missing: d.missing, available: d.available, groups, index, cards, needs, agents: a.agents, keepS: a.keep_s, full: a.running >= a.max, can: a.can });
  look();
}
async function loadProjects() { try { set({ projects: await get<Project[]>("/projects") }); } catch { /* the next minute's try */ } }

export type Status = "needs" | "working" | "review" | "finished" | "ended" | "idle";
export const status = (t: Thread): Status => t.state === "needs you" ? "needs" : t.state === "working" ? "working"
  : t.card?.column === "Review" ? "review" : t.done ? "finished" : t.state === "ended" ? "ended" : "idle";

const waitingIn = (needs: Need[], answered: State["answered"], index: State["index"]) => needs.filter((x) => {
  const a = x.key ? answered[x.key] : undefined;
  return !(a && a.what === JSON.stringify(index.get(x.key!)?.t.menu) && Date.now() - a.at < 8000);
});
export const useWaiting = () => waitingIn(use((s) => s.needs), use((s) => s.answered), use((s) => s.index));

/** A finished thread counts as looked at once it's in front of you. */
export function look() {
  const t = state.focus && state.index.get(state.focus)?.t;
  if (t && t.done && !document.hidden && document.hasFocus()) seen([t.key]);
}
export function seen(keys: string[]) {
  for (const k of keys) {
    const t = state.index.get(k)?.t;
    if (!t) continue;
    t.done = false;
    post(`/sessions/${t.sock}/${t.n}/seen`);
  }
  set({ groups: [...state.groups], needs: state.needs.filter((x) => x.kind !== "finished" || !keys.includes(x.key!)) });
}
const sending: Record<string, ReturnType<typeof post>> = {};  // one at a time to a session: of two at once, the second is typed into the first

// ---------- talking to a session ----------
/** Where a file for a session goes, and its commands come from: the machine it runs on, which its key names if it's another one. */
export const at = (key: string) => { const m = key.match(/@([^/]+)/); return m ? "/on/" + m[1] : ""; };
export async function send(key: string, body: object) {
  const t = state.index.get(key)?.t;
  const r = await (sending[key] = (sending[key] ?? Promise.resolve()).then(() => post(`/sessions/${key}/send`, { ...body, provider: t?.provider, session: t?.session })));
  if (r.error) toast(r.error);
  return r;
}
/** Answers from the list. The question goes along, so if Claude has moved on to another one by the time you
    tap, the gateway sends nothing. */
export async function pick(key: string, n: string) {
  const menu = state.index.get(key)?.t.menu;
  if (!menu) return;
  set({ answered: { ...state.answered, [key]: { what: JSON.stringify(menu), at: Date.now() } } });
  const r = await send(key, { text: n, enter: false, menu });
  if (r.error) { const { [key]: _, ...rest } = state.answered; set({ answered: rest }); }
  setTimeout(load, 700);
}
export const answerWith = (key: string, other: { n: string; multi: boolean } | null) => {
  flushSync(() => set({ other: { ...state.other, [key]: other } }));
  if (other) typeHere();
};
export const isPlain = (m: Menu) => !m.submit && m.options.every((o) => o.checked === null);
export async function cardAct(act: "start" | "open" | "done" | "remove", id: string) {
  if (act === "remove" && !confirm("Delete this card?")) return;
  const r = await post<{ sock: string; n: string }>(act === "done" ? "/board/move" : "/board/" + act, { id, ...(act === "done" ? { column: "Done" } : {}) });
  if (r.error) return toast(r.error);
  await load();
  if (act === "open") open(`${r.sock}/${r.n}`);
}
export async function startAgent(name: string, provider: Provider) {
  const r = await post<{ sock: string; n: string }>(`/projects/${provider}`, { name });
  if (r.error) return toast(r.error);
  set({ sheet: null }); await load(); open(`${r.sock}/${r.n}`);
}

export async function switchAgent(threads: Thread[], target: Provider) {
  if (!confirm(`Share the conversation history and edited file names of ${threads.length === 1 ? threads[0].title : threads.length + " sessions"} with ${labels[target]}? Each opens in a new window in the same folder. Original sessions stay open.`)) return;
  await launch(threads.map((t) => ({ url: `/sessions/${t.key}/switch`, machine: t.machine, body: { session: t.session, target } })));
}

export async function restore(list: Missing[]) {
  if (list.length > 1 && !confirm(`Resume all ${list.length} conversations in their original folders?`)) return;
  await launch(list.map((p) => ({ url: `${p.machine ? "/on/" + p.machine : ""}/search/${p.session}/resume`, machine: p.machine })));
}

async function launch(tasks: { url: string; machine?: string; body?: object }[]) {
  const errors: string[] = [], keys: string[] = [];
  for (const t of tasks) {
    const r = await post<{ sock: string; n: string }>(t.url, t.body);
    if (r.error) errors.push(r.error);
    else keys.push(`${r.sock}${t.machine ? "@" + t.machine : ""}/${r.n}`);
  }
  await load();
  if (tasks.length === 1 && keys.length) open(keys[0]);
  if (errors.length) toast(`${errors.length} failed. ${errors[0]}`);
  else if (tasks.length > 1) toast(`Opened ${keys.length} windows.`);
}

// ---------- panes ----------
// On a computer, panes tile as in tmux, and a click in the tree swaps the focused one. A phone holds one
// pane, and its Back gesture returns to the threads.
const typeHere = () => document.querySelector<HTMLElement>(".pane.on [data-type-here]")?.focus({ preventScroll: true });
function show(patch: Partial<State>, focus: string | null) {
  // flushSync, so that the box exists while iOS still counts this as your tap (it only opens the keyboard,
  // and only lets a page speak, from one).
  flushSync(() => set({ ...patch, focus }));
  if (wide()) localStorage.setItem("brotty-panes", JSON.stringify(state.opened.filter((k) => k.includes("/") || k.startsWith("p:"))));
  look();
  if (focus && wide() && getSelection()?.isCollapsed !== false) typeHere();  // not while you're selecting text to copy
}
export function open(key: string, { split = false, slide = 0 } = {}) {
  let { opened, zoomed } = state;
  if (!wide()) {
    history[opened.length ? "replaceState" : "pushState"]({ pane: true }, "", "#s=" + encodeURI(key));
    opened = [key];
  } else if (!opened.includes(key)) {
    const agent = key.startsWith("a:") ? opened.findIndex((k) => k.startsWith("a:")) : -1;  // one call at a time: it holds the mic and speaks
    const at = agent >= 0 ? agent : split || !state.focus ? opened.length : opened.indexOf(state.focus);
    opened = [...opened.slice(0, at), key, ...opened.slice(at + 1)];
    if (split) zoomed = false;
  }
  show({ opened, zoomed, slide }, key);
}
/** An orchestrator as the main pane, its lanes stacked beside it. */
export const openLanes = (t: Thread) => show({ opened: [t.key, ...t.kids.map((k) => k.key)], zoomed: false }, t.key);
export function close(key: string) {
  const at = state.opened.indexOf(key), opened = state.opened.filter((k) => k !== key);
  if (state.focus !== key) return show({ opened }, state.focus);
  show({ opened, zoomed: false }, opened[Math.min(at, opened.length - 1)] ?? null);
}
export const focusPane = (key: string) => show({}, key);
export const zoom = (key: string) => show({ zoomed: !state.zoomed }, key);
function home() { show({ opened: [] }, null); load(); }
export const back = () => { history.state?.pane ? history.back() : home(); };
/** Ends a pane whichever way this screen does it. */
export const leave = (key: string) => (wide() ? close(key) : back());

/** Round everything that needs you, questions first. */
export function jump() {
  const keys = [...new Set(waitingIn(state.needs, state.answered, state.index).map((x) => x.key ?? `p:${x.group}`))];
  if (keys.length) open(keys[(keys.indexOf(state.focus!) + 1) % keys.length]);
}
/** Next or previous session in the tree, wrapping round. */
export function step(dir: 1 | -1) {
  const ring = [...state.index.keys()].filter((k) => k.includes("/"));
  if (ring.length) open(ring[(ring.indexOf(state.focus!) + dir + ring.length) % ring.length], { slide: dir });
}

// ---------- the user's tmux prefix, on a computer ----------
const near = (dx: number, dy: number) => () => {  // the closest pane in that direction
  const at = (k: string) => { const r = document.querySelector(`.pane[data-key="${CSS.escape(k)}"]`)!.getBoundingClientRect(); return [r.x + r.width / 2, r.y + r.height / 2]; };
  if (!state.focus) return;
  const [x, y] = at(state.focus);
  const to = state.opened.map((k) => ({ k, at: at(k) })).filter((p) => p.k !== state.focus && (p.at[0] - x) * dx + (p.at[1] - y) * dy > 20)
    .sort((p, q) => Math.hypot(p.at[0] - x, p.at[1] - y) - Math.hypot(q.at[0] - x, q.at[1] - y))[0];
  if (to) focusPane(to.k);
};
const KEYS: Record<string, () => void> = {
  e: jump, h: near(-1, 0), l: near(1, 0), k: near(0, -1), j: near(0, 1), n: () => step(1), p: () => step(-1),
  o: () => { const { opened, focus } = state; if (opened.length > 1) focusPane(opened[(opened.indexOf(focus!) + 1) % opened.length]); },
  z: () => { if (state.focus) zoom(state.focus); }, x: () => { if (state.focus) close(state.focus); },
  "/": () => { const f = document.getElementById("find") as HTMLInputElement; f.focus(); f.select(); },
};
Object.assign(KEYS, { ArrowLeft: KEYS.h, ArrowRight: KEYS.l, ArrowUp: KEYS.k, ArrowDown: KEYS.j, s: KEYS["/"] });
function onKey(ev: KeyboardEvent) {
  const start = ev.ctrlKey && !ev.metaKey && !ev.altKey && ev.key === "a";
  if (!wide() || (!state.prefix && !start) || ["Control", "Shift", "Alt", "Meta"].includes(ev.key)) return;
  ev.preventDefault(); ev.stopPropagation();
  if (!state.prefix) return set({ prefix: true });
  set({ prefix: false });
  if (start) (document.activeElement as HTMLInputElement | null)?.select?.();  // C-a C-a: what C-a did
  else KEYS[ev.key]?.();
}

// ---------- whether each part works, and what to do if not ----------
export async function check() {
  let h: { desktop?: boolean; egress?: boolean; agent: boolean; spent: number; cap: number } | null = null;
  try { h = await (await fetch("/health", { signal: AbortSignal.timeout(8000) })).json(); } catch { /* shown as not connected */ }
  const row = (name: string, ok: boolean, fix: string) => ({ name, ok, fix });
  set({ checks: [
    row("Connected to brotty", !!h, "Can't reach the server. If you get to it through Tailscale, is that on, on this device?"),
    ...(h && h.desktop !== undefined ? [row("Desktops", h.desktop, "On the server: systemctl --user restart brotty-gateway"),
      row("Network proxy", !!h.egress, "On the server, in brotty's folder: desktop/run-container.sh --egress"),
      row(`Agents today: $${h.spent.toFixed(2)} of $${h.cap}`, h.spent < h.cap, "Daily cap reached; brotty starts again tomorrow.")] : []),
    ...(h ? [row("Claude Code", h.agent, "claude isn't on the PATH that brotty's service has.")] : []),
    ...(state.mode === "voice" && state.can.voice ? [row("Microphone", window.isSecureContext && !!navigator.mediaDevices, "Open the https:// address; Safari only allows the mic there."),
      row("Voice playback", "speechSynthesis" in window, "This browser can't speak; captions still work.")] : []),
  ] });
}

// ---------- live events from agents ----------
export type AgentEvent = { kind: string; agent?: string; state?: string; text?: string; decision?: string };
export const agentEvents = new Set<(e: AgentEvent) => void>();
function listen() {
  const es = new EventSource("/events");
  es.onerror = () => { if (!state.lost) set({ lost: true }); };
  es.onopen = () => { if (state.lost) { set({ lost: false }); load(); } };
  es.onmessage = (m) => {
    const e = JSON.parse(m.data);
    if (e.kind === "approval") set({ approvals: [...state.approvals.filter((x) => x.id !== e.id), e] });
    if (e.kind === "approval-done") set({ approvals: state.approvals.filter((x) => x.id !== e.id) });
    if (e.kind === "agents" || e.kind === "status") load();
    agentEvents.forEach((f) => f(e));
  };
}

const known = (k: string) => ["missions", "review", "briefing"].includes(k) || k.startsWith("f:") || state.index.has(k) || [...state.groups, ...state.projects].some((p) => "p:" + p.name === k);
const fromHash = () => { try { return decodeURI(location.hash.match(/^#s=(.+)$/)?.[1] ?? ""); } catch { return ""; } };  // also a Telegram alert's link
export async function start() {
  document.addEventListener("keydown", onKey, true);
  // When the keyboard closes, Safari can leave the page shifted up; put it back.
  document.addEventListener("focusout", () => setTimeout(() => { if (!document.activeElement?.matches("input, textarea")) window.scrollTo(0, 0); }, 80));
  window.addEventListener("popstate", () => {
    const k = fromHash();
    if (!k) { if (state.opened.length && !wide()) home(); }
    else if (k !== state.focus && known(k)) wide() ? open(k) : show({ opened: [k] }, k);
  });
  listen(); check();
  await Promise.all([load(), loadProjects()]);
  const link = fromHash();
  if (link) history.replaceState(null, "", "/");  // so Back from the linked pane goes to the threads
  const last = wide() ? list("panes").filter(known) : [];
  if (link && known(link)) open(link);
  else if (last.length) show({ opened: last }, last[0]);
  setInterval(() => { if (!document.hidden) load(); }, 2000);
  setInterval(() => { if (!document.hidden) { loadProjects(); check(); } }, 60000);
  document.addEventListener("visibilitychange", () => { if (!document.hidden) load(); });
}
