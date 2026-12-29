// Search: the prefixes, what was said that matches, and a conversation opened from there. What the prefixes do: gateway/search.py.
import { useEffect, useLayoutEffect, useRef, useState, type KeyboardEvent } from "react";
import { get, labels, post, type Found, type Past } from "./api";
import { ago } from "./format";
import { Msg, timed } from "./Session";
import { focusPane, load, now, open, set, status, toast, use, wide } from "./store";
import { Act, Dot, Head } from "./ui";

const PREFIXES = [["you:", "what you said"], ["claude:", "what Claude said"], ["codex:", "what Codex said"], ["opencode:", "what OpenCode said"], ["pi:", "what Pi said"], ["in:", "a project or thread"], ["file:", "threads that edited a file"], ['"', "exact words"], ["-", "without a word"]];
/** Whether a search has a prefix, so it's about what was said and not a thread's name. */
export const narrowed = (q: string) => /(^|\s)-|\b(you|claude|codex|opencode|pi|in|file):|"/.test(q);

/** Under the empty search box while you're in it. */
export const Hints = () => <div className="hints">{PREFIXES.map(([p, what]) => <button key={p} onMouseDown={(e) => e.preventDefault() /* the box keeps the focus */}
  onClick={() => set({ find: p })}><kbd>{p}</kbd><span className="dim">{what}</span></button>)}</div>;

/** Keys while searching: up and down through what was found, Enter for the first, Escape to be done. */
export function move(e: KeyboardEvent<HTMLElement>) {
  const box = document.getElementById("find")!, all = [box, ...e.currentTarget.querySelectorAll<HTMLElement>("#tree .to, .found .to")], at = all.indexOf(document.activeElement as HTMLElement);
  const to = { ArrowDown: all[at + 1], ArrowUp: all[at - 1] }[e.key];
  if (to && at >= 0) { e.preventDefault(); to.focus(); }
  if (e.key === "Enter" && at === 0) all[1]?.click();
  if (e.key === "Escape") { e.preventDefault(); set({ find: "" }); if (wide() && now().focus) focusPane(now().focus!); }
}

export function Results({ q }: { q: string }) {
  const [said, setSaid] = useState<Found[] | null>(null), [like, setLike] = useState<Found[]>([]);
  useEffect(() => {  // once you've stopped typing; by meaning takes longer, and half a word means nothing
    let latest = true;
    const ask = (more: object, put: (f: Found[]) => void) => () => get<Found[]>("/search?" + new URLSearchParams({ q, ...more })).then((f) => { if (latest) put(f); }, () => {});
    const timers = [setTimeout(ask({}, setSaid), 150), setTimeout(ask({ like: "1" }, setLike), 400)];
    return () => { latest = false; timers.forEach(clearTimeout); };
  }, [q]);
  const more = like.filter((t) => !said?.some((s) => s.sid === t.sid));
  return <>
    {said && <section className="found" aria-label="Said"><h2>Said</h2>{said.length ? said.map((t) => <Talk key={t.sid} t={t} />) : <p className="dim">Nobody said exactly that.</p>}</section>}
    {more.length > 0 && <section className="found" aria-label="Close in meaning"><h2>Close in meaning</h2>{more.map((t) => <Talk key={t.sid} t={t} />)}</section>}
  </>;
}

const useLive = (sid: string) => use((s) => { for (const e of s.index.values()) if (e.t.session === sid) return e.t; });
function Talk({ t }: { t: Found }) {
  const live = useLive(t.sid);
  return <div className="talk">
    <button className="to" onClick={() => open(live ? live.key : "f:" + t.sid)}><b>{live && <Dot s={status(live)} />}{t.title}</b><span className="dim">{t.project} · {ago(Date.parse(t.at) / 1000)}</span></button>
    {t.files?.map((f) => <span className="dim" key={f}>{f.split("/").slice(-3).join("/")}</span>)}
    {t.hits.map((h) => <button className="to hit" key={h.id} onClick={() => open(`f:${t.sid}:${h.id}`)}><span><i>{h.who === "you" ? "You" : labels[h.who]} · </i>
      {h.text.replace(/\*\*|[`|]|^#+ /gm, "").split(/[\x02\x03]/).map((x, i) => (i % 2 ? <mark key={i}>{x}</mark> : x))}</span></button>)}
    {t.more > 0 && <span className="dim">{t.more} more</span>}
  </div>;
}

/** A whole conversation from a search, open or long closed, at the message that was found. */
export function PastPane({ k, on }: { k: string; on: boolean }) {
  const [, sid, id] = k.split(":"), [t, setT] = useState<Past | null>(null), box = useRef<HTMLDivElement>(null), size = use((s) => s.csize), live = useLive(sid)?.key;
  useEffect(() => { get<Past>("/search/" + sid).then(setT, () => toast("That conversation isn't there any more.")); }, [sid]);
  useLayoutEffect(() => {
    const at = box.current!.querySelector(id ? `[data-id="${id}"]` : ":scope > :last-child");
    if (!at) return;
    at.scrollIntoView({ block: at.clientHeight > box.current!.clientHeight ? "start" : "center" });
    if (id) mark(at);
  }, [t]);
  const resume = async () => {
    const r = await post<{ sock: string; n: string }>(`/search/${sid}/resume`);
    if (r.error) return toast(r.error);
    await load(); open(`${r.sock}/${r.n}`);
  };
  return <section className={"pane past" + (on ? " on" : "")} data-key={k}>
    <Head k={k} title={t?.title ?? "Conversation"} crumb={t ? `${t.project} · ${ago(Date.parse(t.at) / 1000)}` : undefined}>
      {live ? <button className="go" onClick={() => open(live)}>Go to thread</button> : t && <Act className="go" run={resume}>Resume</Act>}</Head>
    <div className="tchat" ref={box} style={{ fontSize: size + "rem" }}>{t && timed(t.messages).map((m) => <div key={m.id} data-id={m.id} className={String(m.id) === id ? "at" : ""}><Msg role={m.role} text={m.text} at={m.at} elapsed={m.elapsed} /></div>)}</div>
  </section>;
}

/** Colours the words you searched for in a message, without touching its HTML. */
function mark(at: Element) {
  const words = now().find.replace(/(^|\s)(-\S+|(in|file):\S*|you:|claude:|codex:|opencode:|pi:)/g, " ").match(/[\p{L}\p{N}]+/gu), found = new Highlight();
  if (!words) return;
  const text = document.createTreeWalker(at, NodeFilter.SHOW_TEXT);
  for (let n; (n = text.nextNode());) for (const m of n.nodeValue!.matchAll(new RegExp(`(?<![\\p{L}\\p{N}])(${words.join("|")})`, "giu"))) {
    const r = new Range();
    r.setStart(n, m.index); r.setEnd(n, m.index + m[0].length); found.add(r);
  }
  CSS.highlights.set("found", found);
}
