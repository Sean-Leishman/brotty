// A session that teaches, with /teach (`lessons` in config.toml): Claude's parts are read aloud in Voice mode, and you answer by voice.
// The answer is sent on release (a lesson is a conversation), unlike your other sessions, where it waits in
// the box for you to check. The topic is your first answer.
import { useEffect, useRef, useState } from "react";
import { get, post, type Said } from "./api";
import { plain } from "./format";
import { now, send, set, toast, use } from "./store";
import { closeMic, hear, hush, openMic, speak } from "./voice";
import { Head, Hold, Icon, usePoll, useStick } from "./ui";
import { Msg } from "./Session";

type Lesson = { pane: { sock: string; n: string; title: string } | null; messages: Said[] };
type Item = { role: string; text: string };
const ASK = "What do you want to learn?";
const speakable = (t: string) => plain(t.replace(/```[\s\S]*?```/g, " (code on screen) ").replace(/\|/g, " ")).replace(/\s+/g, " ").trim();

export function LessonPane({ k, on }: { k: string; on: boolean }) {
  const voice = use((s) => s.mode === "voice"), [picking, setPicking] = useState(() => now().picking);
  const [items, setItems] = useState<Item[]>(() => (picking ? [{ role: "claude", text: ASK }] : [])), [title, setTitle] = useState(""), [text, setText] = useState(""), [note, setNote] = useState("");
  const pane = useRef<HTMLElement>(null), lesson = useRef<Lesson | null>(null), shown = useRef(0), aloud = useRef(false), mic = useRef<MediaStream | null>(null);
  const box = useStick<HTMLDivElement>([items]);
  const add = (...more: Item[]) => setItems((l) => [...l, ...more]);
  const unsent = () => setItems((l) => l.filter((x) => x.role !== "you pending"));

  useEffect(() => {
    speak(picking ? ASK : "");  // also unlocks speech on iOS: this runs from your tap
    set({ picking: false });
    return () => { hush(); closeMic(mic.current); };
  }, []);
  usePoll(async () => {
    if (picking) return;
    const l = lesson.current = await get<Lesson>("/learn"), more = l.messages.slice(shown.current);
    shown.current = l.messages.length;
    setTitle(l.pane?.title ?? "Starting…");
    if (more.some((m) => m.role === "you")) unsent();
    if (more.length) add(...more);
    if (aloud.current) more.filter((m) => m.role === "claude").forEach((m) => speak(speakable(m.text)));
    aloud.current = true;  // what's there already is shown, not read out
  }, 2000, pane, picking);

  async function begin(topic: string) {
    add({ role: "you", text: topic }, { role: "say", text: "Starting the lesson…" });
    const before = await get<Lesson>("/learn").catch(() => ({ messages: [] }));
    const r = await post("/learn/start", { topic });
    if (r.error) return add({ role: "say", text: "Couldn't start it: " + r.error });
    setItems([]); shown.current = before.messages.length; aloud.current = true;  // only the new lesson
    setPicking(false);
  }
  async function answer(said: string) {
    const t = said.trim();
    if (!t) return;
    if (picking) return begin(t);
    const p = lesson.current?.pane;
    if (!p) return add({ role: "say", text: "No lesson is running. Start one from + on the threads page." });
    hush(); add({ role: "you pending", text: t });
    const r = await send(`${p.sock}/${p.n}`, { text: t });
    if (r.error) { unsent(); setText((x) => x || t); }
  }
  async function listen() {
    hush();
    try { return mic.current ??= await openMic(); } catch { toast("Mic unavailable. Type your answer, or allow it in Settings → Safari → Microphone."); return null; }
  }
  async function heard(sound: Blob | null) {
    setNote(""); setText("");
    if (sound) answer((await hear("/transcribe", sound)).text ?? "");
  }
  return <section id="learn" ref={pane} className={"pane" + (on ? " on" : "")} data-key={k}>
    <Head k={k} crumb="Lesson" title={picking ? "New lesson" : title}>{voice && <button onClick={hush}>Quiet</button>}</Head>
    <div className="tchat" {...box} aria-live="polite">{items.map((m, i) => <Msg key={i} role={m.role} text={m.text} />)}</div>
    <footer>
      {voice && <Hold id="talk" mic={listen} begin={() => setNote("Listening…")} partial={setText} done={heard}>Hold to answer</Hold>}
      <form onSubmit={(e) => { e.preventDefault(); setText(""); answer(text); }}><input data-type-here value={text} onChange={(e) => setText(e.target.value)} placeholder={note || "Answer"} aria-label="Answer" autoComplete="off" autoCapitalize="off" autoCorrect="off" /><button className="go" aria-label="Send"><Icon name="up" /></button></form>
    </footer>
  </section>;
}
