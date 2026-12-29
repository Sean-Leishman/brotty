import { useRef, useState } from "react";
import { get, labels, post, type Provider } from "./api";
import { Diff } from "./Diff";
import { load, open, toast, use, useWaiting } from "./store";
import { Row } from "./Threads";
import { Act, Head, modelInfo, Name, usePoll, useSwipe } from "./ui";

export function Workflow({ k, on }: { k: string; on: boolean }) {
  const pane = useRef<HTMLElement>(null);
  return <section ref={pane} className={"pane workflow" + (on ? " on" : "")} data-key={k}>
    {k === "review" ? <Queue on={on} pane={pane} /> : <>
      <Head k={k} title={k === "missions" ? "Missions" : "Morning briefing"} />
      <div className="pbody">{k === "missions" ? <Missions /> : <Briefing pane={pane} />}</div>
    </>}
  </section>;
}

function Missions() {
  const projects = use((s) => s.projects), agents = use((s) => s.available), groups = use((s) => s.groups);
  const [project, setProject] = useState(""), [goal, setGoal] = useState("");
  const [lead, setLead] = useState(""), [worker, setWorker] = useState("");
  const name = project || projects[0]?.name, agent = lead || agents[0], helper = worker || agent;
  const options = agents.map((a) => <option value={a} key={a}>{labels[a]}</option>);
  async function start() {
    if (!confirm(`Start a mission in ${name}? The orchestrator may launch up to three workers at once, use provider quota and edit separate checkouts.`)) return;
    const r = await post<{ sock: string; n: string }>("/projects/mission", { name, goal, agent, worker: helper });
    if (r.error) return toast(r.error);
    setGoal(""); await load(); open(`${r.sock}/${r.n}`);
  }
  return <>
    <div className="stack">
      <label>Project<select value={name ?? ""} onChange={(e) => setProject(e.target.value)}>{projects.map((p) => <option key={p.name}>{p.name}</option>)}</select></label>
      <label>Goal<textarea rows={3} maxLength={500} value={goal} placeholder="What should the team deliver?" onChange={(e) => setGoal(e.target.value)} /></label>
      <div className="pair">
        <label>Orchestrator<select value={agent ?? ""} onChange={(e) => setLead(e.target.value)}>{options}</select></label>
        <label>Workers<select value={helper ?? ""} onChange={(e) => setWorker(e.target.value)}>{options}</select></label>
      </div>
      <p className="dim">The orchestrator breaks down the goal, assigns lanes and checks results. You handle permissions and merging.</p>
      <Act className="go" disabled={!name || !agent || !goal.trim()} run={start}>Start mission</Act>
    </div>
    {groups.map((g) => g.threads.filter((t) => t.meta || t.kids.length).map((t) =>
      <div key={t.key} className="group"><h3>{g.name} · {t.kids.length} lanes · {t.kids.filter((x) => x.state === "needs you").length} waiting</h3>
        {t.brotty_goal && <p>{t.brotty_goal}</p>}
        <ul><Row t={t} kids={t.kids} cards={t.cards} /></ul></div>))}
  </>;
}

type Pane = { pane: React.RefObject<HTMLElement | null> };
function Queue({ on, pane }: Pane & { on: boolean }) {
  const index = use((s) => s.index);
  // Keep the order while reviewing. A newly finished job mustn't move a comment to another pane.
  const [queue] = useState(() => [...index.values()].map((e) => e.t).filter((t) => t.provider && !t.lesson && t.state === "idle")
    .sort((a, b) => Number(!!b.done || b.card?.column === "Review") - Number(!!a.done || a.card?.column === "Review") || (b.active ?? 0) - (a.active ?? 0)));
  const [at, setAt] = useState(0);
  const leave = () => !pane.current?.querySelector("textarea") || confirm("Discard your unfinished comment?");
  const choose = (i: number) => { if (i >= 0 && i < queue.length && i !== at && leave()) setAt(i); };
  const move = (dir: 1 | -1) => choose(at + dir);
  const swipe = useSwipe(undefined, move), item = queue[at], e = item && index.get(item.key);
  const current = e && e.t.session === item.session && e.t.provider === item.provider && e.t.cwd === item.cwd;
  return <>
    <div {...swipe}><Head k="review" title="Review" crumb={item ? `${at + 1} of ${queue.length} · Finished first` : "Idle sessions"}>
      <button disabled={!at} onClick={() => move(-1)}>Previous</button>
      <button disabled={at >= queue.length - 1} onClick={() => move(1)}>Next</button>
    </Head>
    {item && <div className="review-title">
      <select aria-label="Session to review" value={at} onChange={(ev) => choose(Number(ev.target.value))}>
        {queue.map((t, i) => <option value={i} key={t.key}>{t.machine && t.machine + " · "}{index.get(t.key)?.g.name} · {t.title}</option>)}
      </select>
      {current && <button onClick={() => leave() && open(item.key)}>Chat</button>}
    </div>}
    {current && <div className="dim review-note">{modelInfo(e.t)} {e.t.card?.note || e.t.claude}</div>}</div>
    {current ? <Diff key={item.key} k={item.key} on={on} pane={pane} to="" /> :
      <p className="pbody dim">{item ? "This session has changed. Reopen Review to refresh the queue." : "No idle coding sessions to review."}</p>}
  </>;
}

type Update = { sid: string; project: string; title: string; provider: Provider; text: string; files: number };
function Briefing({ pane }: Pane) {
  const index = use((s) => s.index), cards = use((s) => s.cards), needs = useWaiting();
  const [report, setReport] = useState<{ since: number; updates: Update[] }>(), [failed, setFailed] = useState(false);
  const refresh = usePoll(async () => {
    try { setReport(await get("/threads/briefing")); setFailed(false); } catch { setFailed(true); }
  }, 60000, pane, "briefing");
  const entries = [...index.values()], decisions = needs.filter((x) => x.kind === "question");
  const reviews = needs.filter((x) => x.kind === "review" || x.kind === "finished");
  const updates = (report?.updates ?? []).map((u) => ({ ...u, key: entries.find(({ t }) => !t.machine && t.session === u.sid)?.t.key ?? "f:" + u.sid }));
  for (const { t, g } of entries) if (report && t.machine && t.provider && t.claude && (t.active ?? 0) >= report.since)
    updates.push({ key: t.key, sid: t.session ?? "", title: t.title, project: g.name + " · " + t.machine, provider: t.provider, text: t.claude, files: 0 });
  const problems = updates.filter((u) => /\b(blocked|failed|crashed|unable to|failures?)\b/i.test(u.text.replace(/\b(0|no) (failed|failures?)\b/gi, "")));
  return <>
    <p className="dim">{report ? "Since " + new Date(report.since * 1000).toLocaleString() : "Reading overnight activity…"} · <button onClick={refresh}>Refresh</button></p>
    {failed && <p className="stale">Couldn't refresh conversation history.</p>}
    <div className="brief-counts"><b>{updates.length} updates</b><b>{decisions.length} waiting</b><b>{reviews.length} to review</b></div>
    <h3>Next steps</h3>
    <div className="stack">
      {decisions.map((x) => {
        const t = x.key ? index.get(x.key)?.t : undefined, card = x.card ? cards.get(x.card) : undefined;
        return <button key={x.key ?? x.card} onClick={() => open(x.key ?? "p:" + x.group)}>Answer · {t ? <Name t={t} /> : card?.task}
          <small>{(t?.question || t?.menu?.text || card?.note)?.slice(0, 200)}</small></button>;
      })}
      {reviews.some((x) => x.key) && <button onClick={() => open("review")}>Inspect finished work and review feedback</button>}
      {reviews.map((x) => !x.key && x.card && <button key={x.card} onClick={() => open("p:" + x.group)}>Review · {cards.get(x.card)?.task}</button>)}
      {problems.map((u) => <button key={u.key} onClick={() => open(u.key)}>Check reported problem · {u.title}</button>)}
      {!needs.length && !problems.length && <p className="dim">No pending decisions or reviews.</p>}
    </div>
    <h3>Latest reports</h3>
    <div className="stack">{updates.map((u) => <button key={u.key} onClick={() => open(u.key)}><small>{u.project} · {labels[u.provider]}{u.files > 0 && ` · ${u.files} files edited`}</small>
      <b>{u.title}</b><p>{u.text}</p></button>)}</div>
    {report && !updates.length && <p className="dim">No agent updates in this period.</p>}
  </>;
}
