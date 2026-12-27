// The side of the page: what needs you, then project → orchestrator → lanes. Also the line of tabs under a pane.
import { useEffect, useRef } from "react";
import type { Card, Group, Need, Thread } from "./api";
import { inline, plain } from "./format";
import { Hints, move, narrowed, Results } from "./Search";
import { answerWith, cardAct, isPlain, jump, open, openLanes, pick, prefer, seen, set, status, use, useWaiting } from "./store";
import { Act, Dot, Html, Icon, Name, Question, State } from "./ui";

export function Side() {
  const index = use((s) => s.index), checks = use((s) => s.checks), needs = useWaiting(), find = use((s) => s.find), q = find.trim();
  const all = [...index.values()].map((e) => e.t), bad = checks.filter((c) => !c.ok), done = needs.filter((x) => x.kind === "finished");
  return <nav id="side" aria-label="Threads" onKeyDown={move}>
    <div className="top"><b>brotty</b><span className="dim">{all.filter((t) => t.state === "working").length} of {all.length} working</span>
      <button aria-label="New" onClick={() => set({ sheet: "new" })}><Icon name="plus" /></button>
      <button aria-label="Settings" onClick={() => set({ sheet: "settings" })}><Icon name="more" /></button></div>
    <div id="search"><input id="find" type="search" placeholder="Search threads and what was said" aria-label="Search" autoComplete="off" autoCapitalize="off" autoCorrect="off" value={find}
      onChange={(e) => set({ find: e.target.value })} />{!q && <Hints />}</div>
    {bad.length > 0 && <button id="bad" onClick={() => set({ sheet: "settings" })}>Not working: {bad.map((c) => c.name.toLowerCase()).join(", ")}</button>}
    {!q && <section id="need" aria-label="Needs you">
      {needs.length ? <h2>Needs you <span className="dim">{needs.length}</span>
        {done.length > 1 && <button className="dim" onClick={() => seen(done.map((x) => x.key!))}>Mark {done.length} as seen</button>}</h2> : <p className="dim">Nothing needs you.</p>}
      {needs.map((x) => <Ask key={`${x.kind} ${x.key} ${x.card}`} x={x} />)}
    </section>}
    {!narrowed(q) && <Tree q={q.toLowerCase()} />}
    {q.length > 1 && <Results q={q} />}
  </nav>;
}

/** One thing that needs you, answered here if a tap can answer it. */
function Ask({ x }: { x: Need }) {
  const e = use((s) => (x.key ? s.index.get(x.key) : undefined)), c = use((s) => (x.card ? s.cards.get(x.card) : undefined));
  const t = e?.t, m = t?.menu, go = () => x.key && open(x.key);
  const to = <button className="to" disabled={!x.key} onClick={go}>
    <Dot s={{ question: "needs", review: "review", finished: "finished" }[x.kind]} /><b>{t ? <Name t={t} /> : c?.task}</b>
    <span className="dim">{[x.group, e?.boss?.role, t?.machine].filter(Boolean).join(" › ")}{x.kind === "finished" && t?.claude && " · " + plain(t.claude.split("\n")[0])}</span></button>;
  if (x.kind === "finished") return <div className="ask finished" data-key={x.key}>{to}<button className="seen" onClick={() => seen([x.key!])}>Seen</button></div>;
  if (x.kind === "review") return <div className="ask review" data-key={x.key}>{to}
    {(t || c?.note) && <Html className="q" html={inline([t && c?.task, c?.note].filter(Boolean).join("\n→ "))} />}
    <div className="opts"><Act className="go" run={() => cardAct("done", x.card!)}>Done</Act>
      {t ? <button onClick={go}>Open</button> : c?.closed && <Act run={() => cardAct("open", c.id)}>Reopen</Act>}</div></div>;
  // A checklist, or a question partly off Claude's screen, needs its own pane.
  return <div className="ask question" data-key={x.key}>{to}
    {m?.whole && isPlain(m) ? <Question key={JSON.stringify(m)} menu={m} pick={(n) => pick(x.key!, n)} other={(o) => { open(x.key!); answerWith(x.key!, o); }} />
      : <><div className="q">{m?.text || t?.question || c?.note || (t?.agent ? "Waiting for your OK." : "Waiting on a question.")}</div>
        {x.key && <div className="opts"><button onClick={go}>Open to answer</button></div>}</>}</div>;
}

function Tree({ q }: { q: string }) {
  const groups = use((s) => s.groups), projects = use((s) => s.projects), folded = use((s) => s.folded);
  const hit = (...s: (string | null | undefined)[]) => !q || s.some((x) => x?.toLowerCase().includes(q));
  const fold = (name: string) => prefer({ folded: folded.includes(name) ? folded.filter((x) => x !== name) : [...folded, name] });
  const shown = groups.map((g) => {
    const all = hit(g.name), live = (c: Card) => c.column !== "Done" && (all || hit(c.task)), own = (t: Thread) => all || hit(t.title, t.role, t.card?.task);
    return { g, cards: g.cards.filter(live), rows: g.threads.map((t) => ({ t, kids: t.kids.filter((k) => own(t) || own(k)), cards: t.cards.filter(live) }))
      .filter((r) => own(r.t) || r.kids.length || r.cards.length) };
  }).filter((x) => x.rows.length || x.cards.length);
  const quiet = projects.filter((p) => !shown.some((x) => x.g.name === p.name) && hit(p.name)), quietOpen = !!q || folded.includes("+quiet");
  return <div id="tree">
    {shown.map(({ g, rows, cards }) => {
      const shut = !q && folded.includes(g.name);
      return <section className="group" key={g.name}>
        <div className="gh"><button className="fold" aria-expanded={!shut} onClick={() => fold(g.name)}><Icon name={shut ? "right" : "down"} /><span>{g.name}</span>{shut && <Tally g={g} />}</button>
          {projects.some((p) => p.name === g.name) && <button className="notes" onClick={() => open("p:" + g.name)}>Notes</button>}</div>
        {!shut && <ul>{rows.map((r) => <Row key={r.t.key} {...r} />)}{cards.map((c) => <CardRow key={c.id} c={c} />)}</ul>}
      </section>;
    })}
    {quiet.length > 0 && <section className="group">
      <div className="gh"><button className="fold" aria-expanded={quietOpen} onClick={() => fold("+quiet")}><Icon name={quietOpen ? "down" : "right"} /><span>Quiet projects</span><span className="dim">{quiet.length}</span></button></div>
      {quietOpen && <ul>{quiet.map((p) => <li key={p.name}><div className="row"><button className="to" onClick={() => open("p:" + p.name)}><span className="t"><span>{p.name}</span></span>
        <span className="state idle">{[p.section, (p.last_date || p.log_date || "").slice(5)].filter(Boolean).join(" · ")}</span></button></div></li>)}</ul>}
    </section>}
  </div>;
}
function Tally({ g }: { g: Group }) {  // what a folded project holds
  const every = g.threads.flatMap((t) => [t, ...t.kids]).map(status);
  return (["needs", "review", "finished", "working", "idle"] as const).filter((s) => every.includes(s))
    .map((s) => <span className="tally" key={s}><Dot s={s} />{every.filter((x) => x === s).length}</span>);
}

export function Row({ t, kids = [], cards = [] }: { t: Thread; kids?: Thread[]; cards?: Card[] }) {
  const on = use((s) => s.focus === t.key), shown = use((s) => s.opened.includes(t.key)), keepS = use((s) => s.keepS), n = t.kids.length;
  const until = (at: number) => new Date((at + keepS) * 1000).toLocaleString([], { weekday: "short", hour: "2-digit", minute: "2-digit" });
  const sub = t.card ? t.card.note || t.card.task : t.agent?.ended ? `Kept until ${until(t.agent.ended)}; a message carries on.` : "";
  return <li>
    <div className={"row" + (shown ? " open" : "") + (on ? " on" : "")} data-key={t.key}>
      <button className="to" title={t.where} onClick={() => open(t.key)}><span className="t"><span><Name t={t} /></span>{sub && <span className="sub">{sub}</span>}</span>{t.machine && <span className="state idle">{t.machine}</span>}<State t={t} /></button>
      <button className="split wideonly" title={n ? `Open with its ${n} lanes` : "Open beside"} aria-label={n ? `Open ${t.title} with its ${n} lanes` : `Open ${t.title} beside`}
        onClick={() => (n ? openLanes(t) : open(t.key, { split: true }))}><Icon name="split" />{n > 0 && n}</button>
    </div>
    {(kids.length > 0 || cards.length > 0) && <ul>{kids.map((k) => <Row key={k.key} t={k} />)}{cards.map((c) => <CardRow key={c.id} c={c} />)}</ul>}
  </li>;
}
/** A board card with no thread open. One with an owner is started by that orchestrator. */
export function CardRow({ c }: { c: Card }) {
  return <li><div className="row card">
    <span className="t"><Html html={inline(c.task)} /></span>{(c.column !== "Queued" || c.by) && <span className="state idle">{c.closed ? "Closed" : c.column}</span>}
    {c.column === "Queued" ? !c.by && <><Act run={() => cardAct("start", c.id)}>Start</Act><Act aria-label="Delete" run={() => cardAct("remove", c.id)}><Icon name="close" /></Act></>
      : c.column !== "Done" && <>{c.closed && <Act run={() => cardAct("open", c.id)}>Reopen</Act>}<Act run={() => cardAct("done", c.id)}>Done</Act></>}
  </div></li>;
}

/** This project's threads as tmux windows with their window numbers, and the way to the next one that needs you. */
export function Tabs() {
  const focus = use((s) => s.focus), groups = use((s) => s.groups), index = use((s) => s.index), prefix = use((s) => s.prefix);
  const rest = useWaiting().filter((x) => x.key !== focus), bar = useRef<HTMLDivElement>(null);
  const g = focus?.startsWith("p:") ? groups.find((x) => x.name === focus.slice(2)) : focus ? index.get(focus)?.g : undefined;
  useEffect(() => { bar.current?.querySelector(".on")?.scrollIntoView({ block: "nearest", inline: "center" }); }, [focus]);
  const tab = (t: Thread, kid = false) => <button key={t.key} className={"tab" + (kid ? " kid" : "") + (t.key === focus ? " on" : "")} role="tab" aria-selected={t.key === focus} data-key={t.key} onClick={() => open(t.key)}>
    <Dot s={status(t)} />{t.where && <span>{t.where.split(":").at(-1)}</span>}<span>{t.meta ? t.role : <Name t={t} />}</span></button>;
  return <footer id="status">
    <div id="tabs" role="tablist" aria-label="This project's threads" ref={bar}>{g && <><span className="in wideonly">{g.name}</span>{g.threads.flatMap((t) => [tab(t), ...t.kids.map((k) => tab(k, true))])}</>}</div>
    {prefix && <span id="prefix">C-a</span>}
    {rest.length > 0 && <button id="next" className={rest.some((x) => x.kind === "question") ? "question" : ""} onClick={jump}>{rest.length} need{rest.length > 1 ? "" : "s"} you<Icon name="right" /></button>}
  </footer>;
}
