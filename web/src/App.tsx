import { useEffect, useState } from "react";
import { get, labels, post } from "./api";
import { inline } from "./format";
import { check, close, focusPane, load, now, open, prefer, set, startAgent, toast, use, useWaiting, useWide, wide } from "./store";
import { AgentPane } from "./Agent";
import { LessonPane } from "./Lesson";
import { PastPane } from "./Search";
import { Session } from "./Session";
import { CardRow, Row, Side, Tabs } from "./Threads";
import { Act, Head, Html, Icon, Sheet } from "./ui";
import { Workflow } from "./Workflow";
import { speak } from "./voice";

export function App() {
  const opened = use((s) => s.opened), focus = use((s) => s.focus), zoomed = use((s) => s.zoomed), message = use((s) => s.toast), waiting = useWaiting().length, one = !useWide() || zoomed;
  useEffect(() => { document.title = waiting ? `(${waiting}) brotty` : "brotty"; }, [waiting]);
  // Panes tile as in tmux: one fills the window, two share it, and from three the first is the main one with
  // the rest stacked beside it.
  const n = opened.length, cols = n > 5 ? 2 : 1, rows = one || n < 3 ? 1 : Math.ceil((n - 1) / cols);
  const grid = { gridTemplateColumns: one || n < 2 ? "minmax(0, 1fr)" : n === 2 ? "repeat(2, minmax(0, 1fr))" : `minmax(0, 3fr) repeat(${cols}, minmax(0, 2fr))`, gridTemplateRows: `repeat(${rows}, minmax(0, 1fr))` };
  return <div id="app" className={n ? "in" : ""}>
    <Side />
    <main id="work" className={(n > 1 ? "many" : "") + (zoomed ? " zoomed" : "")} style={grid}>
      {!n && <div id="empty"><b>Nothing open</b><span>Pick a thread. <Icon name="split" /> on its row opens it beside the others, or an orchestrator with its lanes.</span><span><kbd>C-a</kbd> <kbd>e</kbd> goes to the next one that needs you.</span></div>}
      {opened.map((k, i) => <div className="slot" key={k} style={i === 0 && rows > 1 ? { gridRow: `1 / span ${rows}` } : undefined}
        onClickCapture={() => { if (k !== now().focus && wide()) focusPane(k); }}>{/* on click, not on press: the message box moves in, and would push a button out from under the pointer */}
        <Pane k={k} on={k === focus} /></div>)}
    </main>
    <Tabs />
    <New /><Settings /><Approve />
    {message && <div id="toast" role="alert">{message}</div>}
  </div>;
}
function Pane({ k, on }: { k: string; on: boolean }) {
  if (["missions", "review", "briefing"].includes(k)) return <Workflow k={k} on={on} />;
  return k === "learn" ? <LessonPane k={k} on={on} /> : k.startsWith("a:") ? <AgentPane k={k} on={on} /> : k.startsWith("p:") ? <Notes k={k} on={on} /> : k.startsWith("f:") ? <PastPane k={k} on={on} /> : <Session k={k} on={on} />;
}

/** A project's notes: what it is, where it was left and what's next, from the `project_list` command (server.py, project_status). */
function Notes({ k, on }: { k: string; on: boolean }) {
  const available = use((s) => s.available);
  const name = k.slice(2), p = use((s) => s.projects.find((x) => x.name === name)), g = use((s) => s.groups.find((x) => x.name === name)), [queued, setQueued] = useState<string[]>([]);
  const queue = async (task: string) => { const r = await post("/board/add", { project: name, task }); if (r.error) return toast(r.error); setQueued((q) => [...q, task]); load(); };
  return <section className={"pane project" + (on ? " on" : "")} data-key={k}>
    <Head k={k} title={name} crumb={p && `tmux ${p.session} · ${p.dir.replace(/^\/home\/[^/]+/, "~")}`} />
    <div className="pbody">
      {p?.stale && <p className="stale">{p.stale}</p>}
      {p?.overview && <Html html={inline(p.overview)} />}
      {g && <><h3>Threads</h3><div className="group"><ul>{g.threads.map((t) => <Row key={t.key} t={t} kids={t.kids} cards={t.cards} />)}{g.cards.map((c) => <CardRow key={c.id} c={c} />)}</ul></div></>}
      {p?.last && <><h3>Last</h3><Html html={inline(p.last)} /></>}
      {p && p.next.length > 0 && <><h3>Next{p.next_date && p.next_date !== p.log_date && ` (from ${p.next_date})`}</h3>
        <ol>{p.next.map((x) => <li key={x}><Html html={inline(x)} /><Act disabled={queued.includes(x)} run={() => queue(x)}>{queued.includes(x) ? "Queued" : "Queue"}</Act></li>)}</ol></>}
      {p && available.map((a) => <Act key={a} className="go" run={() => startAgent(name, a)}>Start {labels[a]} here</Act>)}
      {!p && !g && <p className="dim">No sessions open in this project.</p>}
    </div>
  </section>;
}

function New() {
  const available = use((s) => s.available);
  const projects = use((s) => s.projects), full = use((s) => s.full), can = use((s) => s.can), here = use((s) => (s.focus?.startsWith("p:") ? s.focus.slice(2) : s.index.get(s.focus!)?.g.name));
  const [picked, setPicked] = useState(""), [task, setTask] = useState("");
  const name = picked || (projects.find((p) => p.name === here) ?? projects[0])?.name || "";
  async function agent(body: object) {
    const r = await post<{ id: string }>("/agents", body);
    if (r.error) return toast(r.error);
    set({ sheet: null }); await load(); open("a:" + r.id);
  }
  async function queue() {
    if (!task.trim()) return;
    const r = await post("/board/add", { project: name, task: task.trim() });
    if (r.error) return toast(r.error);
    setTask(""); set({ sheet: null }); load();
  }
  return <Sheet name="new" title="New">
    <h3>In a project</h3>
    <div className="stack"><select aria-label="Project" value={name} onChange={(e) => setPicked(e.target.value)}>{projects.map((p) => <option key={p.name}>{p.name}</option>)}</select>
      {available.map((provider) => <Act key={provider} run={() => startAgent(name, provider)}>{labels[provider]} session<small>A new tmux window in that project</small></Act>)}
      <form onSubmit={(e) => { e.preventDefault(); queue(); }}><input placeholder="Or a task to queue" aria-label="Task" autoComplete="off" value={task} onChange={(e) => setTask(e.target.value)} /><button>Queue</button></form></div>
    {can.desktops && <><h3>On its own desktop</h3>
    {full ? <p className="dim">All the desktops this box can hold are running. End one first.</p> : <div className="stack">
      <Act run={() => agent({ fresh: true })}>Conversation<small>A fresh desktop, deleted 24 h after it ends</small></Act>
      <Act run={() => agent({ fresh: true, light: true })}>Light conversation<small>No screen or browser: starts faster, far less memory</small></Act>
      <Act run={async () => { const n = prompt("Name for the new agent (e.g. research, errands):", ""); if (n !== null) await agent({ name: n }); }}>Named agent<small>Keeps its desktop and logins</small></Act></div>}</>}
    {can.lessons && <><h3>Learning</h3>
    <div className="stack"><button onClick={() => { if (now().opened.includes("learn")) close("learn"); set({ sheet: null, picking: true }); open("learn"); }}>Lesson<small>Pick a topic by voice or text</small></button></div></>}
  </Sheet>;
}

const SCHEMES = { "orange-light": "Orange Light", "orange-dark": "Orange Dark", night: "Tokyo Night", graphite: "Graphite", catppuccin: "Catppuccin", gruvbox: "Gruvbox", nord: "Nord", light: "Light" };  // their colours: app.css
type Alerts = { notify_needs: boolean; notify_done: boolean; own_bot: boolean };
function Settings() {
  const { csize, tsize, wrap, mode, checks, sheet, scheme, can } = use((s) => s), [alerts, setAlerts] = useState<Alerts | null>(null);
  useEffect(() => { if (sheet === "settings") { check(); get<Alerts>("/settings").then(setAlerts, () => {}); } }, [sheet, mode]);
  const size = (k: "csize" | "tsize", lo: number, hi: number) => { const by = (d: number) => prefer({ [k]: Number(Math.min(hi, Math.max(lo, now()[k] + d)).toFixed(2)) });
    return <span><button aria-label="Smaller" onClick={() => by(-0.08)}>A−</button><button aria-label="Larger" onClick={() => by(0.08)}>A+</button></span>; };
  const alert = (k: "notify_needs" | "notify_done", name: string) => <Act aria-pressed={!!alerts?.[k]} run={async () => { const r = await post<Alerts>("/settings", { [k]: !alerts?.[k] }); r.error ? toast(r.error) : setAlerts(r as Alerts); }}>{name}</Act>;
  return <Sheet name="settings" title="Settings">
    <div id="schemes" role="group" aria-label="Colours">{Object.entries(SCHEMES).map(([k, name]) => <button key={k} data-scheme={k} aria-pressed={k === scheme} onClick={() => { prefer({ scheme: k }); document.documentElement.dataset.scheme = k; }}>
      <span>{name}</span>{["accent", "amber", "green"].map((c) => <i key={c} style={{ background: `var(--${c})` }} />)}</button>)}</div>
    <div className="opt">Chat text <small className="dim">{Math.round(csize * 100)}%</small>{size("csize", 0.6, 1.3)}</div>
    <div className="opt">Terminal text <small className="dim">{Math.round(tsize * 100)}%</small>{size("tsize", 0.4, 1.1)}</div>
    <div className="opt">Wrap its long lines<span><button aria-pressed={wrap} onClick={() => prefer({ wrap: !wrap })}>Wrap</button></span></div>
    {(can.desktops || can.lessons) && <div className="opt">Agents and lessons<span className="seg">{(["voice", "text"] as const).map((m) => <button key={m} aria-pressed={m === mode} onClick={() => prefer({ mode: m })}>{m === "voice" ? "Voice" : "Text"}</button>)}</span></div>}
    <div className="opt">Telegram<span>{alert("notify_needs", "Needs you")}{alert("notify_done", "Finished")}</span></div>
    {alerts && !alerts.own_bot && <p className="dim">Alerts need brotty's own Telegram bot.</p>}
    <h3>Health</h3>
    <ul id="checks">{checks.map((c) => <li key={c.name} className={c.ok ? "" : "no"}><Icon name={c.ok ? "check" : "close"} />{c.name}{!c.ok && <span className="dim">{c.fix}</span>}</li>)}</ul>
    {can.desktops && <p><a href="/runs">Past runs</a></p>}
    <div className="wideonly"><h3>Keys, after <kbd>C-a</kbd></h3><p className="dim"><kbd>e</kbd> next that needs you · <kbd>h</kbd> <kbd>j</kbd> <kbd>k</kbd> <kbd>l</kbd> <kbd>o</kbd> move between panes · <kbd>n</kbd> <kbd>p</kbd> next and previous thread · <kbd>z</kbd> zoom · <kbd>x</kbd> close · <kbd>/</kbd> search · <kbd>C-a</kbd> select all</p></div>
  </Sheet>;
}

/** Shown wherever you are: a Telegram link may open the page just to answer. */
function Approve() {
  const a = use((s) => s.approvals[0]);
  useEffect(() => { if (a) speak(`${a.who} needs your OK: ${a.action}`); }, [a?.id]);
  if (!a) return null;
  const answer = async (decision: string) => {
    const r = await post("/approval/" + a.id, { decision });
    if (r.error) return toast(r.error);  // still waiting for you
    set({ approvals: now().approvals.filter((x) => x.id !== a.id) });
  };
  return <div id="approval"><div className="card" role="alertdialog" aria-labelledby="what" key={a.id}>
    <span className="state needs">{a.who} needs your OK</span><b id="what">{a.action}</b><div className="q">{a.summary}</div>
    <div className="opts"><Act className="go" run={() => answer("approve")}>Approve</Act><Act className="deny" run={() => answer("deny")}>Deny</Act></div>
  </div></div>;
}
