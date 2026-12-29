// The side of the page: what needs you, then project → orchestrator → lanes. Also the line of tabs under a pane.
import { useEffect, useRef } from "react";
import { labels, post, type Card, type Group, type Need, type Thread } from "./api";
import { duration, inline, plain, timestamp } from "./format";
import { Hints, move, narrowed, Results } from "./Search";
import { answerWith, cardAct, isPlain, jump, load, open, openLanes, pick, prefer, seen, set, status, switchAgent, restore, startAgent, toast, use, useWaiting } from "./store";
import { Act, Dot, Html, Icon, modelInfo, Name, Question, State } from "./ui";

export function Side() {
  const index = use((s) => s.index), checks = use((s) => s.checks), needs = useWaiting(), find = use((s) => s.find), q = find.trim();
  const all = [...index.values()].map((e) => e.t), bad = checks.filter((c) => !c.ok);
  return <nav id="side" aria-label="Threads" onKeyDown={move}>
    <div className="top"><b>brotty</b><span className="dim">{all.filter((t) => t.state === "working").length} of {all.length} working</span>
      <button aria-label="New" onClick={() => set({ sheet: "new" })}><Icon name="plus" /></button>
      <button aria-label="Settings" onClick={() => set({ sheet: "settings" })}><Icon name="more" /></button></div>
    <div id="search"><input id="find" type="search" placeholder="Search threads and what was said" aria-label="Search" autoComplete="off" autoCapitalize="off" autoCorrect="off" value={find}
      onChange={(e) => set({ find: e.target.value })} />{!q && <Hints />}</div>
    {!q && <div className="workflows">{["Missions", "Review", "Briefing"].map((name) =>
      <button key={name} onClick={() => open(name.toLowerCase())}>{name}</button>)}</div>}
    {bad.length > 0 && <button id="bad" onClick={() => set({ sheet: "settings" })}>Not working: {bad.map((c) => c.name.toLowerCase()).join(", ")}</button>}
    {!q && <div className="side-overview">
      <Agents threads={all} />
      <Health threads={all} />
      <Projects />
    </div>}
    {!q && <Inbox needs={needs} />}
    {!narrowed(q) && <Tree q={q.toLowerCase()} />}
    {q.length > 1 && <Results q={q} />}
  </nav>;
}

function Inbox({ needs }: { needs: Need[] }) {
  const index = use((s) => s.index), cards = use((s) => s.cards);
  const groups: Record<string, Need[]> = { Approvals: [], Questions: [], Blockers: [], Failures: [], "Ready for review": [], Finished: [] };
  for (const x of needs) {
    const t = x.key && index.get(x.key)?.t, note = (x.card && cards.get(x.card)?.note) || "";
    const prompt = (t && (t.menu?.text || t.question)) || "";
    if (x.kind === "finished") groups.Finished.push(x);
    else if (x.kind === "question" && t) {
      const approval = t.agent || /trust this folder|permission required|allow once|allow always|run this command|would you like to (run|allow|make)|do you want to proceed/i.test(prompt);
      groups[approval ? "Approvals" : "Questions"].push(x);
    } else if (/\b(failed|failure|crashed|error)\b/i.test(note) && !/\b(0|no) (failed|failures?|errors?)\b/i.test(note)) groups.Failures.push(x);
    else if (/\b(blocked|blocker|decision|waiting for)\b/i.test(note)) groups.Blockers.push(x);
    else groups[x.kind === "review" ? "Ready for review" : "Questions"].push(x);
  }
  return <section id="need" aria-label="Inbox"><h2>Inbox {needs.length > 0 && <span className="dim">{needs.length}</span>}
    {groups.Finished.length > 1 && <button className="dim" onClick={() => seen(groups.Finished.map((x) => x.key!))}>Mark all as seen</button>}</h2>
    {Object.entries(groups).map(([name, items]) => items.length > 0 && <details className="inbox-group" key={name} open={name === "Approvals" || name === "Questions"}>
      <summary>{name} <span className="dim">{items.length}</span></summary>
      {items.map((x) => <Ask key={`${x.kind} ${x.key} ${x.card}`} x={x} />)}
    </details>)}
    {!needs.length && <p className="dim">Inbox is clear.</p>}
  </section>;
}

function Health({ threads }: { threads: Thread[] }) {
  const missing = use((s) => s.missing), offline = use((s) => s.offline), lost = use((s) => s.lost);
  const quiet = threads.filter((t) => t.state === "working" && t.active && Date.now() / 1000 - t.active > 3600);
  const count = offline.length + missing.length + quiet.length + Number(lost);
  return <details className="recap"><summary>Session health <span className="dim">{count ? `${count} alert${count === 1 ? "" : "s"}` : "No alerts"}</span></summary>
    <div>
      {lost && <p>Lost connection to Brotty. Reconnecting…</p>}
      {offline.map((name) => <p key={name}>{name} is unreachable. Session status may be out of date.</p>)}
      {missing.map((m) => <p key={(m.machine ?? "") + m.session}>{m.machine} {m.title} · <Act run={() => restore([m])}>Restore</Act></p>)}
      {quiet.map((t) => <p key={t.key}><button onClick={() => open(t.key)}><Name t={t} /></button> No terminal activity for an hour.</p>)}
      {!count && <p className="dim">No disconnected machines, closed sessions or quiet agents.</p>}
    </div>
  </details>;
}

function Projects() {
  const groups = use((s) => s.groups), projects = use((s) => s.projects), available = use((s) => s.available);
  return <details className="recap dashboard"><summary>Projects <span className="dim">{groups.length}</span></summary><div>
    {groups.map((g) => {
      const threads = g.threads.flatMap((t) => [t, ...t.kids]), active = threads.filter((t) => t.state === "working").length;
      const waiting = threads.filter((t) => t.state === "needs you").length, finished = threads.filter((t) => t.done || t.state === "ended").length;
      return <section key={g.name}><button className="to" onClick={() => open("p:" + g.name)}><b>{g.name}</b>
        <span className="dim">{active} working · {waiting} waiting · {finished} finished</span></button>
        {projects.some((p) => p.name === g.name) && <div className="opts">{available.map((a) => <Act key={a} run={() => startAgent(g.name, a)}>Start {labels[a]}</Act>)}</div>}</section>;
    })}
    {!groups.length && projects.map((p) => <button className="to" key={p.name} onClick={() => open("p:" + p.name)}>{p.name}</button>)}
  </div></details>;
}

function Agents({ threads }: { threads: Thread[] }) {
  const { usage, missing, available } = use((s) => s);
  const exhausted = usage.find((u) => !u.remaining), reset = (at: number) => new Date(at * 1000).toLocaleString([], { weekday: "short", hour: "numeric", minute: "2-digit" });
  return <details className="recap agents">
    <summary>Usage <span className="dim">{exhausted ? `${labels[exhausted.agent]} exhausted` : missing.length ? `Restore ${missing.length}` : "Switch agent"}</span></summary>
    <div>
      {available.map((a) => {
        const windows = usage.filter((u) => u.agent === a);
        const group = threads.filter((t) => t.provider === a && t.session && !t.lesson && !t.machine);
        return <section key={a}>
          <b>{labels[a]}</b>
          {windows.length ? windows.map((w) => <p className="dim" key={w.span}>{w.span} · {w.remaining}% left · resets {reset(w.reset)} · updated {reset(w.at)}</p>) : <p className="dim">No current usage report</p>}
          {group.length > 0 && <div className="opts">{available.filter((b) => b !== a && !usage.some((u) => u.agent === b && !u.remaining)).map((b) =>
            <Act key={b} run={() => switchAgent(group, b)}>Switch {group.length === 1 ? labels[a] : `all ${group.length}`} to {labels[b]}</Act>)}</div>}
        </section>;
      })}
      {missing.length > 0 && <section><b>Closed sessions</b>
        {missing.length > 1 && <Act run={() => restore(missing)}>Restore all {missing.length}</Act>}
        {missing.map((p) => <div key={(p.machine ?? "") + p.session}><p>{labels[p.provider]} · {p.title}</p>
          <span className="dim">{p.machine} {p.where} · {p.session.slice(-8)}</span>
          <div className="opts"><Act run={() => restore([p])}>Restore</Act><Act run={async () => {
            const r = await post(`${p.machine ? "/on/" + p.machine : ""}/search/${p.session}/dismiss`);
            if (r.error) toast(r.error); else await load();
          }}>Dismiss</Act></div></div>)}</section>}
    </div>
  </details>;
}

/** One thing that needs you, answered here if a tap can answer it. */
function Ask({ x }: { x: Need }) {
  const e = use((s) => (x.key ? s.index.get(x.key) : undefined)), c = use((s) => (x.card ? s.cards.get(x.card) : undefined));
  const t = e?.t, m = t?.menu, go = () => open(x.key ?? "p:" + x.group);
  const to = <button className="to" onClick={go}>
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
        {x.key && <div className="opts"><button onClick={go}>{t?.provider && t.provider !== "claude" ? "Open session" : "Open to answer"}</button></div>}</>}</div>;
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
  const sub = t.brotty_goal || (t.card ? t.card.note || t.card.task : t.agent?.ended ? `Kept until ${until(t.agent.ended)}; a message carries on.` : "");
  const sent = timestamp(t.sent);
  return <li>
    <div className={"row" + (shown ? " open" : "") + (on ? " on" : "")} data-key={t.key}>
      <button className="to" title={t.where} onClick={() => open(t.key)}><span className="t"><span><Name t={t} /></span>
        {modelInfo(t) && <span className="sub">{modelInfo(t)}</span>}
        {sent && <span className="sub">Sent {sent}{t.state === "idle" && t.duration != null && " · Worked " + duration(t.duration)}</span>}
        {sub && <span className="sub">{sub}</span>}</span>{t.machine && <span className="state idle">{t.machine}</span>}<State t={t} /></button>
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
