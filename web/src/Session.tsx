// A Claude Code session in tmux: a chat read from its transcript, Claude's own screen, or what it has changed.
import { memo, useEffect, useMemo, useRef, useState } from "react";
import { get, type Chat, type Edit, type Said } from "./api";
import { Composer } from "./Composer";
import { Count, Diff, Lines, Path } from "./Diff";
import { ansi, md } from "./format";
import { answerWith, now, prefer, send, set, toast, use, type View } from "./store";
import { Head, Html, Icon, Name, Question, usePoll, useStick, useSwipe } from "./ui";

// What was said, by session, so a chat you've had open shows at once and only what's new is fetched.
const heard = new Map<string, Pick<Chat, "tag" | "messages">>();
const before = (k: string): Chat | null => { const h = heard.get(k); return h ? { ...h, queued: [], menu: null, busy: null, mode: null, draft: null } : null; };

export function Session({ k, on }: { k: string; on: boolean }) {
  const e = use((s) => s.index.get(k)), other = use((s) => s.other[k]);
  const [view, setView] = useState<View>(() => now().view), [chat, setChat] = useState<Chat | null>(() => before(k)), [text, setText] = useState(""), [gone, setGone] = useState(false), [file, setFile] = useState("");
  const [slide] = useState(() => ({ 1: " slide-l", [-1]: " slide-r" })[now().slide] ?? "");
  const pane = useRef<HTMLElement>(null), raw = useRef("");
  const again = usePoll(async () => {
    if (view === "diff") return;
    const r = await fetch(view === "chat" ? `/sessions/${k}/chat?have=${heard.get(k)?.tag ?? ""}` : `/sessions/${k}/screen?cols=${columns(pane.current!.querySelector(".tscreen")!)}`);
    setGone(r.status === 404);
    if (!r.ok) return;
    const got = await r.text();
    if (view === "term") return setText(got.replace(/\s+$/, ""));
    if (got === raw.current) return;  // redrawn only when something changed, so reading isn't disturbed
    raw.current = got;
    const c: Chat = { ...heard.get(k), ...JSON.parse(got) };
    heard.set(k, { tag: c.tag, messages: c.messages });
    setChat(c);
  }, on ? 1000 : 3000, pane, view);
  const swipe = useSwipe(), menu = chat?.menu;
  const answer = (body: object) => send(k, body).then(() => setTimeout(again, 250));  // what Claude makes of it, without waiting for the next round
  useEffect(() => { if (chat && !menu && other) answerWith(k, null); }, [chat]);  // the question went away
  return <section ref={pane} className={`pane thread ${view}${on ? " on" : ""}`} data-key={k}>
    <div {...swipe}><Head k={k} title={e ? <Name t={e.t} /> : "Session"} crumb={e && [e.g.name, e.boss?.role, e.t.machine, e.t.where].filter(Boolean).join(" › ")}>
      <span className="seg" role="group" aria-label="View">{([["chat", "Chat"], ["term", "Claude"], ["diff", "Diff"]] as const).map(([v, name]) =>
        <button key={v} aria-pressed={v === view} onClick={() => { setView(v); setFile(""); if (v !== "diff") prefer({ view: v }); }}>{name}</button>)}</span></Head></div>
    {view === "diff" ? <Diff k={k} on={on} pane={pane} to={file} /> : <>{view === "chat" ? <Talk k={k} chat={chat} slide={slide} diff={(path) => { setFile(path); setView("diff"); }} />
      : <Terminal text={text} slide={slide} page={(key) => send(k, { key })} />}
    <div className="under">
      {gone && <div className="tmenu">This window has been closed.</div>}
      {view === "chat" && menu && <div className="tmenu"><Question key={JSON.stringify(menu)} menu={menu} pick={(n) => answer({ text: n, enter: false, menu })}
        tick={(n) => answer({ toggle: n })} submit={() => answer({ submit: true })} other={(o) => answerWith(k, o)} /></div>}
      {view === "chat" && chat?.draft && !menu && <div className="tmenu draft"><span className="dim">{chat.draft.history || "In Claude's box, not sent"}</span>{chat.draft.text}
        <div className="opts"><button className="go" onClick={() => answer({ key: "Enter" })}>Send</button><button onClick={() => answer({ clear: true })}>Clear</button></div></div>}
      {on && <Composer k={k} view={view} chat={chat} again={again} />}
    </div></>}
  </section>;
}

function Terminal({ text, slide, page }: { text: string; slide: string; page: (key: "PPage" | "NPage") => void }) {
  const size = use((s) => s.tsize), wrap = use((s) => s.wrap), box = useStick<HTMLPreElement>([text, size, wrap]), swipe = useSwipe(page), wheel = useRef(0), html = useMemo(() => ansi(text), [text]);
  return <pre {...box} {...swipe} className={"tscreen" + (wrap ? " wrap" : "") + slide} style={{ fontSize: size + "rem" }} dangerouslySetInnerHTML={{ __html: html }}
    onWheel={(ev) => {  // the computer's wheel pages Claude's history too; a trackpad fires many events per flick
      const b = ev.currentTarget, up = ev.deltaY < 0;
      if (Math.abs(ev.deltaY) < Math.abs(ev.deltaX) || (up ? b.scrollTop > 0 : b.scrollHeight - b.scrollTop - b.clientHeight > 2) || Date.now() - wheel.current < 250) return;
      wheel.current = Date.now(); page(up ? "PPage" : "NPage");
    }} />;
}

/** How many terminal columns fit across the pane at the chosen text size. The gateway narrows the session's
    tmux window to this, so Claude Code redraws to fit instead of being shrunk to fit. Never more than the
    window: on the iPhone the box once grew with its own text and asked for more each time. */
function columns(screen: HTMLElement) {
  const cs = getComputedStyle(screen), probe = document.createElement("span");
  probe.textContent = "M".repeat(100);
  probe.style.cssText = `position:absolute;visibility:hidden;white-space:pre;font-family:${cs.fontFamily};font-size:${cs.fontSize}`;
  document.body.append(probe);
  const ch = probe.getBoundingClientRect().width / 100;
  probe.remove();
  return Math.floor((Math.min(document.documentElement.clientWidth, screen.clientWidth) - parseFloat(cs.paddingLeft) - parseFloat(cs.paddingRight)) / ch);
}

function Talk({ k, chat, slide, diff }: { k: string; chat: Chat | null; slide: string; diff: (path: string) => void }) {
  const sent = use((s) => s.pending), size = use((s) => s.csize), swipe = useSwipe();
  // Waiting messages: Claude Code's own queue (so it includes what was typed at the desk), and what you sent here that hasn't reached the queue or the transcript yet.
  const norm = (s: string) => s.replace(/\s+/g, " ").trim();
  const there = chat ? [...chat.messages.filter((m) => m.role === "you").slice(-20).map((m) => m.text), ...chat.queued].map(norm) : [];
  const waits = (x: { key: string; text: string }) => x.key === k && !there.some((s) => s.includes(norm(x.text).slice(0, 80)));
  const mine = sent.filter((x) => waits(x) && !norm(chat?.draft?.text ?? "").includes(norm(x.text)));  // still in Claude's box: shown there, as not sent
  useEffect(() => {
    const left = now().pending.filter((x) => (x.key !== k || waits(x)) && Date.now() - x.at < 30 * 60e3);
    if (left.length < now().pending.length) set({ pending: left });
  }, [chat]);
  const box = useStick<HTMLDivElement>([chat?.messages.length, chat?.messages.at(-1)?.text, chat?.queued.length, mine.length, !!chat?.busy, size]);
  const parts = useMemo(() => split(chat?.messages ?? []), [chat?.messages]);
  return <div {...box} {...swipe} className={"tchat" + slide} style={{ fontSize: size + "rem" }} aria-live="polite">
    {parts.map((p) => p.steps ? <Steps key={p.id} k={k} steps={p.steps} diff={diff} /> : <Msg key={p.id} role={p.role} text={p.text} />)}
    {[...(chat?.queued ?? []).map((text) => [text, "Queued"]), ...mine.map((x) => [x.text, Date.now() - x.at < 10e3 ? "Sending" : "Sent"])]
      .map(([text, how], i) => <div className="msg you pending" key={i}>{text}<span>{how}</span></div>)}
    {chat?.busy && <div className="busy">{chat.busy.replace(/^\S\s+/, "").replace(/\s*·?\s*esc to interrupt/, "")}</div>}
    {chat && !parts.length && !mine.length && <p className="dim">Nothing said yet.</p>}
  </div>;
}
export const Msg = memo(({ role, text }: { role: string; text: string }) => role === "claude" ? <Html className="msg md" html={md(text)} /> : <div className={"msg " + role}>{text}</div>);

type Part = { id: string; role: Said["role"]; text: string; steps?: Said[] };
/** The transcript with each run of tool calls as one part. The gateway sends the last 600 messages, so
    positions shift; a part is known by its text, and how many the same came before. */
function split(messages: Said[]) {
  const parts: Part[] = [], count = new Map<string, number>();
  for (const m of messages) {
    const last = parts.at(-1);
    if (m.role === "tool" && last?.steps) { last.steps.push(m); continue; }
    const like = m.role + m.text.slice(0, 80), n = (count.get(like) ?? 0) + 1;
    count.set(like, n);
    parts.push({ id: `${n} ${like}`, ...m, steps: m.role === "tool" ? [m] : undefined });
  }
  return parts;
}
type Of = { k: string; diff: (path: string) => void };
function Steps({ steps, ...of }: { steps: Said[] } & Of) {  // what Claude did, one line until you ask
  const [all, setAll] = useState(false), edits = steps.flatMap((s) => s.edit ?? []);
  if (steps.length === 1) return <div className="steps"><Step s={steps[0]} {...of} /></div>;
  return <div className="steps">
    <button aria-expanded={all} onClick={() => setAll(!all)}><Icon name={all ? "down" : "right"} />{steps.length} steps{!all && <span className="step">{steps.at(-1)!.text}</span>}
      <Count f={{ added: edits.reduce((n, e) => n + e.added, 0), removed: edits.reduce((n, e) => n + e.removed, 0) }} /></button>
    {all && steps.map((s, i) => <Step key={s.edit?.id ?? i} s={s} {...of} />)}
  </div>;
}
function Step({ s, k, diff }: { s: Said } & Of) {  // an edit opens to the lines it changed
  const [d, setD] = useState<Edit | null>(null), e = s.edit, near = e?.file.split("/").slice(-3).join("/") ?? "";
  if (!e) return <span className="step">{s.text}</span>;
  const toggle = () => { if (d) setD(null); else get<Edit>(`/sessions/${k}/edits/${e.id}`).then(setD, () => toast("brotty can't read that edit any more.")); };
  return <div className="edit"><button aria-expanded={!!d} title={e.file} onClick={toggle}><Icon name={d ? "down" : "right"} />{s.text.split(" · ")[0]}<Path f={{ path: near, old_path: near, status: "modified" }} /><Count f={e} /></button>
    {d && <div className="lines">{d.cut ? <p className="dim">Too long to show here.</p> : d.hunks.length ? <Lines f={d} /> : <p className="dim">Nothing changed.</p>}</div>}
    {d?.path && <button className="link" onClick={() => diff(d.path!)}>Open in Diff</button>}</div>;
}
