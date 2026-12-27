// An agent on its own desktop: a voice call over its screen, or a text chat under it.
import { useEffect, useRef, useState, type MouseEvent } from "react";
import { get, post } from "./api";
import { plain } from "./format";
import { agentEvents, leave, load, toast, use } from "./store";
import { closeMic, hear, hush, openMic, speak } from "./voice";
import { Act, Dot, Head, Hold, Icon, useStick } from "./ui";
import { Msg } from "./Session";

type Line = { id: number; text: string; cls: string };
type Item = { kind: string; text: string };
let ids = 0;

export function AgentPane({ k, on }: { k: string; on: boolean }) {
  const id = k.slice(2), a = use((s) => s.agents.find((x) => x.id === id)), voice = use((s) => s.mode === "voice"), lost = use((s) => s.lost);
  const [lines, setLines] = useState<Line[]>([]), [chat, setChat] = useState<Item[]>([]), [mine, setMine] = useState("");  // mine: sent, not yet echoed back
  const [takeover, setTakeover] = useState(false), [mic, setMic] = useState<MediaStream | null>(null), [text, setText] = useState("");
  const screen = useRef<HTMLImageElement>(null), line = useRef(0), words = useRef(""), input = useRef<HTMLInputElement>(null);
  const caption = (text: string, cls = "") => { const id = ++ids; setLines((l) => [...l, { id, text, cls }].slice(-3)); return id; };
  const recaption = (id: number, text: string | null) => setLines((l) => l.flatMap((x) => (x.id !== id ? [x] : text === null ? [] : [{ ...x, text }])));

  useEffect(() => {
    get<Item[]>(`/agents/${id}/history`).catch(() => []).then((h) => setChat(h.length ? h : [{ kind: "say", text: `${a?.name} is ready. What should it do?` }]));
    const heard = (e: { kind: string; agent?: string; state?: string; text?: string; decision?: string }) => {
      if (e.agent !== id) return;
      const say = (text: string, cls = "", kind = "say") => { caption(plain(text), cls); setChat((c) => [...c, { kind, text }]); };
      if (e.kind === "approval-done") say({ approve: "Approved.", deny: "Denied.", timeout: "No answer, so denied.", stopped: "Approval cancelled." }[e.decision!] ?? e.decision!, "you");
      if (e.kind === "status" && e.state === "stopped") say("Stopped.", "you");
      if (e.kind === "status" && e.state === "takeover") caption("You have the controls. The agent is paused.", "you");
      if (e.kind === "you") { setMine(""); say(e.text!, "you", "you"); }
      if (e.kind === "say" || e.kind === "result") { say(e.text!, e.kind === "result" ? "result" : "", e.kind); speak(plain(e.text!)); }
    };
    agentEvents.add(heard);
    return () => { agentEvents.delete(heard); hush(); };
  }, []);
  useEffect(() => {
    if (!voice) return;
    speak("");  // iOS only allows speech after a tap; this unlocks it
    let gone = false, got: MediaStream | null = null;
    openMic().then((m) => { got = m; gone ? closeMic(m) : setMic(m); }, () => { if (!gone) caption("Mic unavailable. Type instead, or pick Text in Settings.", "you"); });
    return () => { gone = true; closeMic(got); setMic(null); };
  }, [voice]);
  const watched = a && !a.light && !a.ended;
  useEffect(() => {
    if (!watched) return;
    let timer = 0, over = false;
    const next = () => {  // the next frame only after the last one arrives
      const img = new Image();
      img.onload = () => { if (over) return; if (screen.current) screen.current.src = img.src; timer = window.setTimeout(next, 300); };
      img.onerror = () => { if (!over) timer = window.setTimeout(next, 1500); };
      img.src = `/agents/${id}/screen.jpg?${Date.now()}`;
    };
    next();
    return () => { over = true; clearTimeout(timer); };
  }, [watched]);
  const wasLost = useRef(lost);
  useEffect(() => { if (lost !== wasLost.current) caption(lost ? "Connection lost. Reconnecting…" : "Reconnected.", "you"); wasLost.current = lost; }, [lost]);

  const act = (what: string, body = {}) => post(`/agents/${id}/${what}`, body);
  async function said(sound: Blob | null) {
    const mine = line.current;
    if (!sound) return recaption(mine, null);
    recaption(mine, (words.current || "Listening") + " …");
    const { text } = await hear(`/agents/${id}/voice`, sound);
    recaption(mine, null);  // the gateway echoes the final words back as your caption
    if (!text) caption("Didn't catch that.", "you");
  }
  async function submit() {
    const t = text.trim();
    if (!t) return;
    setText("");
    if (takeover) return act("input", { kind: "type", text: t });  // keep the keyboard up
    if (voice) input.current!.blur();
    setMine(t);  // at once: a kept conversation's container takes a while to start again
    const r = await act("task", { text: t });
    if (r.error) { setMine(""); setText((now) => now || t); toast(r.error); }
  }
  function click(ev: MouseEvent<HTMLImageElement>) {  // in take-over, a tap clicks the same spot on the agent's screen
    if (!takeover) return;
    const img = ev.currentTarget, r = img.getBoundingClientRect(), scale = Math.min(r.width / img.naturalWidth, r.height / img.naturalHeight);
    const x = (ev.clientX - r.left - (r.width - img.naturalWidth * scale) / 2) / scale, y = (ev.clientY - r.top - (r.height - img.naturalHeight * scale) / 2) / scale;
    if (x >= 0 && y >= 0 && x <= img.naturalWidth && y <= img.naturalHeight) act("input", { kind: "click", x, y });
  }

  if (!a) return <section className={"pane" + (on ? " on" : "")} data-key={k}><Head k={k} title="Agent" /><p className="pbody dim">This agent has been removed.</p></section>;
  return <section id="call" className={`pane ${voice ? "voice" : "text"}${a.light ? " light" : ""}${on ? " on" : ""}`} data-key={k}>
    <Head k={k} crumb="Own desktops" title={<><Dot s={lost ? "lost" : { running: "working", waiting: "needs", ended: "ended" }[a.state] ?? "idle"} /> {a.name}</>}>
      <Clock />
      {!a.light && <button aria-pressed={takeover} onClick={() => { setTakeover(!takeover); takeover ? caption("Handed back. It waits for your next message.", "you") : act("takeover"); }}>{takeover ? "Hand back" : "Take over"}</button>}
      {id !== "brotty" /* the main agent stays; its ✕ ends the call and starts the next one fresh */ && <Act run={async () => {
        if (!confirm("Remove this agent? Its desktop and workspace are deleted.")) return;
        leave(k); await act("remove"); load();
      }}>Remove</Act>}
    </Head>
    {!a.light && <div id="stage" className={takeover ? "takeover" : ""}><img id="screen" ref={screen} alt="the agent's screen" onClick={click} />
      {voice && <Captions lines={lines} />}</div>}
    {(!voice || a.light) && <Words chat={chat} mine={mine} />}
    <footer>
      {a.state === "running" && <button className="halt" onClick={() => act("stop")}>Stop</button>}
      {voice && <Hold id="talk" disabled={!mic || takeover} mic={async () => mic} begin={() => { hush(); words.current = ""; line.current = caption("…", "you"); }}
        partial={(t) => { words.current = t; recaption(line.current, t + " …"); }} done={said}>{mic ? "Hold to talk" : "No mic"}</Hold>}
      {voice && <Act id="end" run={async () => { const r = await act("end"); r.error ? toast(r.error) : leave(k); }}>End call</Act>}
      {on && <form onSubmit={(e) => { e.preventDefault(); submit(); }}><input ref={input} data-type-here value={text} onChange={(e) => setText(e.target.value)} placeholder={takeover ? "Type on the agent's screen" : "Message"} aria-label="Message" autoComplete="off" autoCapitalize="off" autoCorrect="off" /><button className="go" aria-label="Send"><Icon name="up" /></button></form>}
      {takeover && <div id="keys">{[["Return", "⏎ Enter"], ["Tab", "Tab"], ["BackSpace", "⌫"], ["Escape", "Esc"]].map(([key, name]) => <button key={key} onClick={() => act("input", { kind: "key", key })}>{name}</button>)}</div>}
    </footer>
  </section>;
}
function Words({ chat, mine }: { chat: Item[]; mine: string }) {
  const box = useStick<HTMLDivElement>([chat, mine]);
  return <div className="tchat" {...box} aria-live="polite">
    {chat.map((m, i) => <Msg key={i} role={m.kind === "result" ? "claude" : m.kind} text={m.kind === "result" ? m.text : plain(m.text)} />)}
    {mine && <div className="msg you pending">{mine}</div>}
  </div>;
}
const Captions = ({ lines }: { lines: Line[] }) => <div id="captions" aria-live="polite">{lines.map((l) => <div key={l.id} className={"line " + l.cls}>{l.text}</div>)}</div>;
function Clock() {
  const [t0] = useState(Date.now), [, tick] = useState(0), s = Math.floor((Date.now() - t0) / 1000);
  useEffect(() => { const t = setInterval(() => tick((n) => n + 1), 1000); return () => clearInterval(t); }, []);
  return <span className="clock">{String(Math.floor(s / 60)).padStart(2, "0")}:{String(s % 60).padStart(2, "0")}</span>;
}
