// What a session's checkout has changed, read and commented on as in tuicr. gateway/review.py keeps the review.
import { memo, useEffect, useLayoutEffect, useMemo, useRef, useState, type KeyboardEvent, type MouseEvent, type RefObject } from "react";
import { flushSync } from "react-dom";
import { labels, post, type Changed, type Failed, type Review, type Talk } from "./api";
import { ago, md } from "./format";
import { toast, use, wide } from "./store";
import { Act, Html, Icon, usePoll } from "./ui";

type Row = { t: string; old?: number; new?: number; text: string; hunk: number; mark?: [number, number] };
type Spot = { path: string; from: number; to: number };  // rows of a file; -1 is its heading
type Box = { at: string; text: string; save: (text: string) => Promise<Failed> };  // where the comment box is open: see `at` below
type View = { base: string; to: string };  // to is empty for the files as they are now
type Do = { box: (b: Box | null) => void; post: (what: string, body: object) => Promise<Failed>; here: (what: string, body: object) => Promise<Failed>; pick: (path: string, i: number) => void; fold: (path: string, open?: boolean) => void };

const rowsKept = new WeakMap<object, Row[]>();
function rowsOf(f: Pick<Changed, "hunks">): Row[] {
  let rows = rowsKept.get(f);
  if (rows) return rows;
  rows = f.hunks.flatMap((h, hunk) => {
    let o = h.old, n = h.new;
    const out: Row[] = h.lines.map((l) => ({ t: l[0], text: l.slice(1), hunk, ...(l[0] !== "+" && { old: o++ }), ...(l[0] !== "-" && { new: n++ }) }));
    for (let i = 0; i < out.length;) {  // lines replaced one for one: mark the part that differs
      let gone = i, come;
      while (out[gone]?.t === "-") gone++;
      for (come = gone; out[come]?.t === "+";) come++;
      if (gone > i && come - gone === gone - i) for (let j = i; j < gone; j++) differ(out[j], out[j + gone - i]);
      i = Math.max(come, i + 1);
    }
    return out;
  });
  rowsKept.set(f, rows);
  return rows;
}
function differ(a: Row, b: Row) {
  const short = Math.min(a.text.length, b.text.length);
  let head = 0, tail = 0;
  while (head < short && a.text[head] === b.text[head]) head++;
  while (tail < short - head && a.text.at(-1 - tail) === b.text.at(-1 - tail)) tail++;
  if (a.text.slice(0, head).trim().length + tail < short / 3) return;  // another line altogether
  a.mark = [head, a.text.length - tail]; b.mark = [head, b.text.length - tail];
}

/** The row a thread hangs under: its lines, found again if they've moved. None if they're not in the diff any more. */
function place(t: Talk, rows: Row[]) {
  if (t.commit) return null;  // numbered as in that commit
  const no = (r?: Row) => r?.[t.side];
  if (!t.code) { const i = rows.findIndex((r) => no(r) === t.end); return i < 0 ? null : i; }
  const own = rows.map((r, i) => ({ r, i })).filter(({ r }) => no(r) !== undefined), n = t.code.length;
  const fits = own.flatMap((x, j) => t.code!.every((l, d) => own[j + d]?.r.text === l && no(own[j + d].r) === no(x.r)! + d) ? [j] : []);
  const best = fits.sort((a, b) => Math.abs(no(own[a].r)! - t.start!) - Math.abs(no(own[b].r)! - t.start!))[0];
  return best === undefined ? null : own[best + n - 1].i;
}

/** What a selection is about: a comment is on one side, so the old one when it has removed lines and no added ones. */
function lines(rows: Row[], s: Spot) {
  const all = rows.slice(Math.min(s.from, s.to), Math.max(s.from, s.to) + 1), has = (t: string) => all.some((r) => r.t === t), side = has("-") && !has("+") ? "old" as const : "new" as const;
  const own = all.filter((r) => r[side] !== undefined);
  return { side, start: own[0][side]!, end: own.at(-1)![side]!, code: own.map((r) => r.text) };
}
const count = (n: number, what: string) => `${n} ${what}${n === 1 ? "" : "s"}`;

const KEYS = "j k line · ] [ change · } { file · m M comment · g G top, end · ) ( commit, ;l pick commits · c comment, V more lines first, C on the file, ;c on it all · a reply · i edit · dd delete · x resolve · r reviewed · o fold · ;S send · R reload";

/** `to` is a file to open at, from an edit in the chat. */
export function Diff({ k, on, pane, to }: { k: string; on: boolean; pane: RefObject<HTMLElement | null>; to: string }) {
  const thread = use((s) => s.index.get(k)?.t);
  const [d, setD] = useState<Review | null>(null), [bad, setBad] = useState(""), [view, setView] = useState<View | null>(null);
  const [spot, setSpot] = useState<Spot | null>(null), [more, setMore] = useState(false), [box, setBox] = useState<Box | null>(null);
  const [folds, setFolds] = useState<Record<string, boolean>>({}), [list, setList] = useState<"" | "commits" | "files">(""), [several, setSeveral] = useState(false), [help, setHelp] = useState(false);
  const scroll = useRef<HTMLDivElement>(null), wanted = useRef(view), writing = useRef(false), reach = useRef(false), typed = useRef(""), aim = useRef(to);
  wanted.current = view; writing.current = !!box;

  // Stays with the base it first showed, so that when Claude commits, the review you're in doesn't move on without you.
  const again = usePoll(async () => {
    if (writing.current) return;  // nothing moves under you while you write
    const r = await fetch(`/sessions/${k}/diff?` + new URLSearchParams({ ...(view ?? (d && { base: d.base, to: d.to })), ...(d && { have: d.tag }) }));
    if (r.status === 404) return setBad("This window has been closed.");
    if (r.status === 204 || !r.ok) return;
    const got: Review & Failed = await r.json();
    if (wanted.current !== view || writing.current) return;
    setBad(got.error ?? "");
    if (!got.error) { setD(got); setSpot((s) => s && s.to < (got.files.find((f) => f.path === s.path)?.hunks.reduce((n, h) => n + h.lines.length, 0) ?? -1) ? s : null); }
  }, on ? 3000 : 10000, pane, view);

  const files = d?.files ?? [], isOpen = (f: Changed) => folds[f.path] ?? !(f.reviewed || f.added + f.removed > 400);
  const talk = useMemo(() => {
    const of = new Map<string, Talk[]>();
    for (const t of d?.threads ?? []) {
      const f = d!.files.find((f) => f.path === t.path), p = f?.path ?? "";
      if (t.loose && !(f && place(t, rowsOf(f)) !== null)) continue;  // made in another view, on code that isn't in this one
      of.set(p, [...(of.get(p) ?? []), t]);
    }
    return of;
  }, [d]);

  const latest = useRef<Do>(null!);
  latest.current = {
    box: (b) => flushSync(() => setBox(b)),  // while iOS still counts it as your tap, or the keyboard stays shut
    post: async (what, body) => {
      const r = await post(`/sessions/${k}/diff/${what}`, body);
      if (r.error) { toast(r.error); return r; }
      writing.current = false;
      await again();  // the box goes once what you wrote has taken its place
      setBox(null);
      if (wide()) scroll.current?.focus({ preventScroll: true });
      return r;
    },
    here: (what, body) => latest.current.post(what, { base: d!.base, to: d!.to, ...body }),
    pick: (path, i) => {
      if (more && spot?.path === path) return setSpot({ ...spot, to: inHunk(path, spot.from, i) });
      setSpot(spot?.path === path && spot.from === i && spot.to === i ? null : { path, from: i, to: i }); setMore(false);
    },
    fold: (path, open) => setFolds((all) => { const { [path]: _, ...rest } = all; return open === undefined ? rest : { ...rest, [path]: open }; }),
  };
  const stable = useMemo<Do>(() => ({ box: (b) => latest.current.box(b), post: (w, b) => latest.current.post(w, b), here: (w, b) => latest.current.here(w, b), pick: (p, i) => latest.current.pick(p, i), fold: (p, o) => latest.current.fold(p, o) }), []);
  const file = (path?: string) => files.find((f) => f.path === path);
  /** Line numbers only run on within one change, so a selection stays in the one it began in. */
  const inHunk = (path: string, from: number, to: number) => {
    const rows = rowsOf(file(path)!), step = to < from ? 1 : -1;
    while (rows[to]?.hunk !== rows[from]?.hunk) to += step;
    return to;
  };

  const jumpTo = (f: Changed) => {
    if (!isOpen(f)) stable.fold(f.path, true);
    requestAnimationFrame(() => scroll.current?.querySelector(`[data-f="${files.indexOf(f)}"]`)?.scrollIntoView());
  };

  // --- which commits ---
  const commits = d?.commits ?? [], first = d?.to ? commits.findIndex((c) => c.sha === d.to) : 0, last = commits.findIndex((c) => c.parent === d?.base);  // newest first
  const show = (v: View) => { setView(v); setSpot(null); setMore(false); setList(""); setSeveral(false); };
  const one = (i: number) => show({ base: commits[i].parent, to: commits[i].sha });
  const pickCommit = (i: number) => {
    if (!several || first < 0 || last < 0) return one(i);
    const a = Math.min(first, i), b = Math.max(i < first ? last : first, i);
    show({ base: commits[b].parent, to: a ? commits[a].sha : "" });
  };
  useEffect(() => {
    if (!d || !aim.current) return;
    const f = file(aim.current), all = d.trunk && !(d.base === d.trunk.base && !d.to);
    if (!f && all) return show({ base: d.trunk!.base, to: "" });  // committed since: look through the whole branch
    aim.current = "";
    if (f) jumpTo(f); else toast("That file isn't in this diff. Pick an earlier commit at the top.");
  }, [d]);
  const step = (by: 1 | -1) => { const i = first === last ? first - by : by > 0 ? last : first; if (commits[i]) one(i); };

  // --- what the buttons and the keys do ---
  const chosen = spot && spot.to >= 0 && isOpen(file(spot.path)!) ? lines(rowsOf(file(spot.path)!), spot) : null;
  const comment = () => chosen ? stable.box({ at: `${spot!.path}:${Math.max(spot!.from, spot!.to)}`, text: "", save: (text) => stable.here("comment", { text, file: spot!.path, ...chosen }).then((r) => { if (!r.error) { setSpot(wide() ? { ...spot!, from: spot!.to } : null); setMore(false); } return r; }) })
    : spot ? onFile(spot.path) : onAll();
  const onAll = () => { stable.box({ at: "all", text: "", save: (text) => stable.here("comment", { text }) }); scroll.current!.scrollTop = 0; };
  const onFile = (path: string) => stable.box({ at: `${path}:-1`, text: "", save: (text) => stable.here("comment", { text, file: path }) });
  const send = async () => { const n = d!.unsent, r = await stable.here("send", { provider: thread?.provider, session: thread?.session }); if (!r.error) toast(`Sent ${count(n, "comment")} to ${labels[thread?.provider ?? "claude"]}.`); };
  const go = (s: Spot) => { reach.current = true; setSpot(s); };
  useLayoutEffect(() => {
    if (!reach.current || !spot) return;
    reach.current = false;
    scroll.current?.querySelector(`[data-f="${files.findIndex((f) => f.path === spot.path)}"]`)?.querySelector(spot.to < 0 ? ".fh" : `[data-i="${spot.to}"]`)?.scrollIntoView({ block: "nearest" });
  }, [spot]);
  useEffect(() => { if (on && wide()) scroll.current?.focus({ preventScroll: true }); }, [on, !d]);

  function onKey(e: KeyboardEvent) {
    if (["Shift", "Control"].includes(e.key) || (e.target as Element).matches("textarea") || e.metaKey || e.altKey || !d || (e.ctrlKey && !"du".includes(e.key))) return;
    const stops = files.flatMap((f) => [{ path: f.path, i: -1, hunk: -1 }, ...(isOpen(f) ? rowsOf(f).map((r, i) => ({ path: f.path, i, hunk: r.hunk })) : [])]);
    const at = spot ? stops.findIndex((s) => s.path === spot.path && s.i === spot.to) : -1, here = stops[at];
    const to = (j: number) => {
      const s = stops[Math.max(0, Math.min(stops.length - 1, j))];
      if (!s) return;
      if (more && spot) { if (s.path === spot.path && s.i >= 0) go({ ...spot, to: inHunk(spot.path, spot.from, s.i) }); } else go({ path: s.path, from: s.i, to: s.i });
    };
    const find = (dir: 1 | -1, is: (s: typeof stops[0], j: number) => boolean) => { for (let j = at + dir; j >= 0 && j < stops.length; j += dir) if (is(stops[j], j)) return to(j); };
    const hung = (path: string, i: number) => (talk.get(path) ?? []).filter((t) => (t.start === null ? -1 : place(t, rowsOf(file(path)!))) === i);
    const thread = here && (hung(here.path, here.i).find((t) => !t.resolved) ?? hung(here.path, here.i)[0]), mine = thread?.notes.findLast((n) => !n.who);
    const key = typed.current + (e.ctrlKey ? "^" : "") + e.key;
    typed.current = "";
    const act: Record<string, () => void> = {
      j: () => to(at + 1), ArrowDown: () => to(at + 1), k: () => to(at - 1), ArrowUp: () => to(at - 1), "^d": () => to(at + 15), "^u": () => to(at - 15), gg: () => to(0), G: () => to(stops.length - 1),
      "]": () => find(1, (s, j) => s.hunk >= 0 && (stops[j - 1].hunk !== s.hunk || stops[j - 1].path !== s.path)), "[": () => find(-1, (s, j) => s.hunk >= 0 && (stops[j - 1].hunk !== s.hunk || stops[j - 1].path !== s.path)),
      "}": () => find(1, (s) => s.i < 0), "{": () => find(-1, (s) => s.i < 0), m: () => find(1, (s) => hung(s.path, s.i).length > 0), M: () => find(-1, (s) => hung(s.path, s.i).length > 0),
      c: comment, C: () => here && onFile(here.path), V: () => { if (chosen) setMore(!more); }, a: () => thread && reply(thread, stable), i: () => mine && change(thread!, mine, stable),
      dd: () => { if (mine) stable.post("delete", { review: thread!.review, id: mine.id }); }, x: () => { if (thread) stable.post("resolve", { review: thread.review, id: thread.id, on: !thread.resolved }); },
      r: () => { const f = file(here?.path); if (f) { review(f, stable); go(heading(f)); } }, o: () => { const f = file(here?.path); if (f) { stable.fold(f.path, !isOpen(f)); go(heading(f)); } },
      ")": () => step(1), "(": () => step(-1), ";l": () => setList(list === "commits" ? "" : "commits"), ";c": onAll, ";S": () => { if (d.unsent) send(); }, R: again, "?": () => setHelp(!help), Escape: () => { setMore(false); setHelp(false); if (!more && !help) setSpot(null); },
    };
    if (["g", "d", ";"].includes(key)) typed.current = key;
    else if (!act[key]) return;
    else act[key]();
    e.preventDefault();
  }

  if (!d) return <div className="diff"><p className="none">{bad || "Reading the changes…"}</p></div>;
  const done = files.filter((f) => f.reviewed).length, [plus, minus] = files.reduce((n, f) => [n[0] + f.added, n[1] + f.removed], [0, 0]), lost = talk.get("") ?? [];
  const branch = !!d.trunk && d.base === d.trunk.base && !d.to && last > 0;
  const name = branch ? `Everything since ${d.trunk!.name}` : first < 0 || last < 0 ? "The review you have open" : first === last ? commits[first].name : commits[first].id ? `${last - first + 1} commits` : `${count(last - first, "commit")} + uncommitted`;
  const notes = (n: number) => n > 0 && <span className="dim">{count(n, "comment")}</span>;
  return <div className="diff" onKeyDown={onKey}>
    {files.length > 0 && !box && <Decisions k={k} d={d} act={stable} />}
    <div className="dbar">
      <button aria-expanded={list === "commits"} aria-label={`Commits: ${name}`} onClick={() => setList(list === "commits" ? "" : "commits")}><span className="path"><b>{name}</b></span><Icon name={list === "commits" ? "down" : "right"} /></button>
      <button aria-expanded={list === "files"} onClick={() => setList(list === "files" ? "" : "files")}>{count(files.length, "file")} <Count f={{ added: plus, removed: minus }} /><Icon name={list === "files" ? "down" : "right"} /></button>
    </div>
    {list === "commits" && <ul className="dlist">
      <li><button aria-pressed={several} onClick={() => setSeveral(!several)}><span className="path">{several ? "Now tap where it should reach to" : "Several commits…"}</span></button></li>
      {d.trunk && <li><button aria-current={branch} onClick={() => show({ base: d.trunk!.base, to: "" })}><span className="path"><b>Everything since {d.trunk.name}</b></span>{notes(d.trunk.notes)}</button></li>}
      {commits.map((c, i) => <li key={c.sha}><button aria-current={first >= 0 && i >= first && i <= last} onClick={() => pickCommit(i)}>{c.id && <code>{c.id}</code>}<span className="path"><b>{c.name}</b></span>{notes(c.notes)}</button></li>)}</ul>}
    {list === "files" && <ul className="dlist">{files.map((f) => <li key={f.path}><button onClick={() => { setList(""); jumpTo(f); }}>
      <Path f={f} />{talk.has(f.path) && <span className="dim">{count(talk.get(f.path)!.length, "thread")}</span>}<Count f={f} />{f.reviewed && <Icon name="check" />}</button></li>)}</ul>}
    <div className="dscroll" ref={scroll} tabIndex={0} data-type-here>
      {bad && <p className="none">{bad}</p>}
      {box?.at === "all" && <Write box={box} close={() => setBox(null)} />}
      {lost.map((t) => <Thread key={t.id} t={t} box={box} act={stable} lost />)}
      {files.map((f, i) => <File key={f.path} f={f} i={i} open={isOpen(f)} talk={talk.get(f.path) ?? NONE} spot={spot?.path === f.path ? spot : null} act={stable}
        box={box && (box.at.startsWith(f.path + ":") || (talk.get(f.path) ?? NONE).some((t) => box.at === t.id || t.notes.some((n) => n.id === box.at))) ? box : null} />)}
      {d.more > 0 && <p className="none">And {count(d.more, "more file")}. Read the rest in nvim.</p>}
      {!files.length && <p className="none">Nothing has changed.</p>}
    </div>
    <div className="under">
      {help && <p className="dim">{KEYS}</p>}
      <div className="dfoot"><span className="dim">{chosen ? `${chosen.side === "old" ? "Old line" : "Line"}${chosen.start === chosen.end ? ` ${chosen.start}` : `s ${chosen.start}–${chosen.end}`}` : `${done} of ${files.length} reviewed`}</span>
        {chosen && <button aria-pressed={more} onClick={() => setMore(!more)}>More lines</button>}
        <button onClick={chosen ? comment : onAll}>{chosen ? "Comment" : "Comment on it all"}</button>
        {d.unsent > 0 && <Act className="go" run={send}>Send {d.unsent}</Act>}</div>
    </div>
  </div>;
}
const NONE: Talk[] = [];

function Decisions({ k, d, act }: { k: string; d: Review; act: Do }) {
  const result = d.assessment, head = d.commits[0].sha;
  const clips = d.to ? [] : d.files.filter((f) => f.status !== "deleted" && /\.(mp4|webm|mov)$/i.test(f.path));
  const complete = !d.more && !d.files.some((f) => f.cut);
  async function assess() {
    if (confirm(`Send the displayed diff to ${d.reviewer} at high effort for a read-only review? This uses Codex quota.`))
      await act.here("assess", { version: d.version, model: d.reviewer });
  }
  async function approve() {
    if (d.approved || confirm(`Record approval for ${head.slice(0, 10)} on this machine? You still perform the merge separately.`))
      await act.here("approve", { version: d.version, on: !d.approved });
  }
  return <details className="recap">
    <summary>{d.approved ? "Approved for merge" : "Review options"}{result?.running ? " · Reviewing…" : result?.text ? " · Findings ready" : ""}
      {clips.length > 0 && ` · ${count(clips.length, "clip")}`}</summary>
    <div>
      {d.reviewer && <Act disabled={result?.running || !complete} run={assess}>Review with {d.reviewer} · high effort</Act>}
      {!d.reviewer && <p className="dim">No high-effort Codex model reported here.</p>}
      {!complete && <p className="dim">The diff is truncated. Pick a smaller range to review.</p>}
      {result?.error && <p role="alert">{result.error}</p>}
      {result?.text && <><p>{result.model} · high effort</p><Html className="md" html={md(result.text)} /></>}
      {clips.map((f) => <Clip key={d.version + f.path} k={k} base={d.base} file={f.path} />)}
      {!head || d.to ? <p className="dim">Approval requires a clean checkout at the latest commit.</p>
        : d.trunk && d.base !== d.trunk.base ? <p className="dim">Select everything since {d.trunk.name} for merge approval.</p>
        : !d.trunk && d.base !== d.commits[0].parent ? <p className="dim">Select the latest commit for approval.</p>
        : <div className="opts"><Act run={approve} disabled={!d.approved && (!complete || !!d.unsent || result?.running)}>
          {d.approved ? "Withdraw approval" : "Approve for merge"} · {head.slice(0, 8)}</Act></div>}
    </div>
  </details>;
}

function Clip({ k, base, file }: { k: string; base: string; file: string }) {
  const [src, setSrc] = useState("");
  useEffect(() => () => { if (src) URL.revokeObjectURL(src); }, [src]);
  async function play() {
    try {
      const r = await fetch(`/sessions/${k}/clip?` + new URLSearchParams({ base, file }));
      if (!r.ok) return toast("Clip unavailable. Check the file and the 64 MB limit.");
      setSrc(URL.createObjectURL(await r.blob()));
    } catch { toast("Couldn't load the clip."); }
  }
  return <p>{src ? <video playsInline controls src={src} aria-label={file} /> : <Act run={play}>Load clip · {file}</Act>}</p>;
}
const heading = (f: Changed): Spot => ({ path: f.path, from: -1, to: -1 });
const reply = (t: Talk, act: Do) => act.box({ at: t.id, text: "", save: (text) => act.post("reply", { review: t.review, id: t.id, text }) });
const change = (t: Talk, n: Talk["notes"][0], act: Do) => act.box({ at: n.id, text: n.text, save: (text) => act.post("edit", { review: t.review, id: n.id, text }) });
const review = (f: Changed, act: Do) => { act.fold(f.path); return act.here("reviewed", { file: f.path, hash: f.hash, on: !f.reviewed }); };

export const Count = ({ f }: { f: { added: number; removed: number } }) => <span className="count">{f.added > 0 && <i>+{f.added}</i>}{f.removed > 0 && <s>−{f.removed}</s>}</span>;
export const Path = ({ f }: { f: Pick<Changed, "path" | "status" | "old_path"> }) => { const at = f.path.lastIndexOf("/") + 1; return <span className="path"><b>{f.path.slice(at)}</b> <span className="dim">{f.path.slice(0, at)}{f.status !== "modified" && ` ${f.status}`}{f.old_path !== f.path && ` from ${f.old_path}`}</span></span>; };

const tone = (r: Row) => ({ "+": " add", "-": " del" })[r.t] ?? "";
const Line = ({ r }: { r: Row }) => <><span>{r.new ?? r.old}</span>
  <code>{r.mark && r.mark[1] > r.mark[0] ? <>{r.text.slice(0, r.mark[0])}<mark>{r.text.slice(...r.mark)}</mark>{r.text.slice(r.mark[1])}</> : r.text}</code></>;
/** The lines of one edit, to read only. */
export const Lines = ({ f }: { f: Pick<Changed, "hunks"> }) => rowsOf(f).map((r, i, all) => <div key={i} className={"dl" + tone(r) + (i && r.hunk !== all[i - 1].hunk ? " next" : "")}><Line r={r} /></div>);

const File = memo(({ f, i, open, talk, spot, box, act }: { f: Changed; i: number; open: boolean; talk: Talk[]; spot: Spot | null; box: Box | null; act: Do }) => {
  const rows = rowsOf(f), under = new Map<number, Talk[]>(), lost: Talk[] = [];
  for (const t of talk) { const at = t.start === null && !t.commit ? -1 : place(t, rows); if (at === null) lost.push(t); else under.set(at, [...(under.get(at) ?? []), t]); }
  const at = (r: number) => <>{(under.get(r) ?? NONE).map((t) => <Thread key={t.id} t={t} box={box} act={act} />)}{box?.at === `${f.path}:${r}` && <Write box={box} close={() => act.box(null)} />}</>;
  const pick = (e: MouseEvent) => { const row = (e.target as Element).closest<HTMLElement>(".dl"); if (row && getSelection()?.isCollapsed !== false) act.pick(f.path, Number(row.dataset.i)); };  // not while you're selecting text to copy
  const low = spot && Math.min(spot.from, spot.to), high = spot && Math.max(spot.from, spot.to);
  return <section data-f={i}>
    <div className={"fh" + (spot?.to === -1 ? " sel" : "")}>
      <button className="fold" aria-expanded={open} onClick={() => act.fold(f.path, !open)}><Icon name={open ? "down" : "right"} /><Path f={f} /></button><Count f={f} />
      <button className="tick" role="checkbox" aria-checked={f.reviewed} aria-label="Reviewed" title="Reviewed (r)" onClick={() => review(f, act)}><span>{f.reviewed && <Icon name="check" />}</span></button>
    </div>
    {at(-1)}
    {open && <div onClick={pick}>{rows.map((r, j) => <div key={j}>
      {r.hunk !== rows[j - 1]?.hunk && (j > 0 || f.hunks[0].at) && <div className="dh">{f.hunks[r.hunk].at}</div>}
      <div className={"dl" + tone(r) + (spot && j >= low! && j <= high! ? " sel" : "")} data-i={j}><Line r={r} /></div>
      {at(j)}
    </div>)}</div>}
    {open && !rows.length && <p className="none">{f.cut ? "Too long to show here. Read it in nvim." : f.status === "renamed" ? "Only its name changed." : "Not text, or nothing in it."}</p>}
    {lost.map((t) => <Thread key={t.id} t={t} box={box} act={act} lost />)}
  </section>;
});

function Thread({ t, box, act, lost }: { t: Talk; box: Box | null; act: Do; lost?: boolean }) {
  const [open, setOpen] = useState(false), first = t.notes[0];
  if (t.resolved && !open) return <button className="dt done" onClick={() => setOpen(true)}><Icon name="check" />{first.who ?? "You"}: {first.text}</button>;
  return <div className="dt">
    {lost && <div className="dim">{t.path ? `${t.path}${t.start ? `:${t.start}` : ""}${t.commit ? `, at commit ${t.commit}` : ". This code has changed since"}` : "On all of it"}</div>}
    {lost && t.code && <pre>{t.code.join("\n")}</pre>}
    {t.notes.map((n) => box?.at === n.id ? <Write key={n.id} box={box} close={() => act.box(null)} /> : <div key={n.id} className="dn">
      <p><b>{n.who ?? "You"}</b><span className="dim">{ago(n.at)}{!n.who && !t.forge && (n.sent ? " · sent" : " · not sent")}{t.forge && " · for the pull request, from nvim"}</span>
        {!n.who && !t.forge && <><button onClick={() => change(t, n, act)}>Edit</button><Act run={() => act.post("delete", { review: t.review, id: n.id })}>Delete</Act></>}</p>
      <Html className="md" html={md(n.text)} /></div>)}
    {box?.at === t.id ? <Write box={box} close={() => act.box(null)} /> : !t.forge && <p><button onClick={() => reply(t, act)}>Reply</button>
      <Act run={() => { setOpen(false); return act.post("resolve", { review: t.review, id: t.id, on: !t.resolved }); }}>{t.resolved ? "Reopen" : "Resolve"}</Act></p>}
  </div>;
}

function Write({ box, close }: { box: Box; close: () => void }) {
  const [text, setText] = useState(box.text), ref = useRef<HTMLTextAreaElement>(null);
  useLayoutEffect(() => { const b = ref.current!; b.style.height = "auto"; b.style.height = b.scrollHeight + "px"; }, [text]);
  // On a phone near the top, clear of the keyboard, with some of the code still above it.
  useLayoutEffect(() => { const b = ref.current!; b.focus({ preventScroll: true }); b.setSelectionRange(b.value.length, b.value.length); b.parentElement!.scrollIntoView({ block: wide() ? "nearest" : "start" }); }, []);
  const save = async () => { if (text.trim()) await box.save(text.trim()); };
  return <div className="dt write"><textarea ref={ref} rows={2} aria-label="Comment" placeholder="Comment" value={text} onChange={(e) => setText(e.target.value)}
    onKeyDown={(e) => { if (e.key === "Escape") { e.stopPropagation(); close(); } if (e.key === "Enter" && !e.shiftKey && !e.nativeEvent.isComposing) { e.preventDefault(); save(); } }} />
    <p><Act className="go" disabled={!text.trim()} run={save}>Save</Act><button onClick={close}>Cancel</button></p></div>;
}
