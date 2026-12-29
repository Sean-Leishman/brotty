// The message box: in the focused pane, with a draft kept for each session.
import { useEffect, useLayoutEffect, useRef, useState } from "react";
import { get, labels, post, type Chat } from "./api";
import { answerWith, at, now, prefer, send, set, toast, use, type Attachment, type View } from "./store";
import { closeMic, hear, openMic } from "./voice";
import { Act, Hold, Icon, useSwipe } from "./ui";

const EMPTY = { text: "", att: [] as Attachment[] };
const MODES = { auto: "Auto", manual: "Manual", edits: "Accept edits", plan: "Plan" };
const KEYS: [string, string, string?][] = [["Enter", "⏎"], ["Escape", "Esc"], ["Up", "↑"], ["Down", "↓"], ["PPage", "PgUp"], ["NPage", "PgDn"], ["Tab", "Tab"], ["BTab", "⇤", "Shift-Tab: switch mode"], ["C-c", "^C"]];
type Command = { name: string; desc?: string };
const commands: Record<string, Promise<Command[]>> = {};

export function Composer({ k, view, chat, again }: { k: string; view: View; chat: Chat | null; again: () => void }) {
  const provider = use((s) => s.index.get(k)?.t.provider) ?? "claude";
  const draft = use((s) => s.drafts[k]) ?? EMPTY, other = use((s) => s.other[k]), voice = use((s) => s.mode === "voice" && s.can.voice), cwd = use((s) => s.index.get(k)?.t.cwd) ?? "", keys = use((s) => s.keys);
  const [note, setNote] = useState(""), [cmds, setCmds] = useState<Command[]>([]);
  const box = useRef<HTMLTextAreaElement>(null), file = useRef<HTMLInputElement>(null), swipe = useSwipe();
  const saved = () => now().drafts[k] ?? EMPTY;  // this session's, even if you've moved on since an upload began
  const put = (patch: Partial<typeof EMPTY>) => set({ drafts: { ...now().drafts, [k]: { ...saved(), ...patch } } });

  // Grows as you type or dictate, so you can read and fix it before Send.
  useLayoutEffect(() => { const b = box.current!; b.style.height = "auto"; b.style.height = b.scrollHeight + "px"; }, [draft.text]);
  // "/" lists the session's commands (Claude Code's own, your skills, the project's and the plugins'). They're asked for
  // before you type it, and again when you do if that failed: a tab can stay open for days.
  const from = at(k) + "/commands?agent=" + provider + "&cwd=" + encodeURIComponent(cwd), typed = draft.text.match(/^\/(\S*)$/)?.[1].toLowerCase(), slash = typed !== undefined;
  useEffect(() => { (commands[from] ??= get<Command[]>(from)).then(setCmds, () => { delete commands[from]; }); }, [from, slash]);
  const hits = typed === undefined ? [] : cmds.filter((c) => c.name.toLowerCase().includes(typed))
    .sort((a, b) => Number(b.name.toLowerCase().startsWith(typed)) - Number(a.name.toLowerCase().startsWith(typed))).slice(0, 8);

  async function submit() {
    const d = saved(), mine = { key: k, at: Date.now(), text: "" };
    // One line: a newline sent to the session would press Enter halfway through the message.
    const text = mine.text = [...d.att.flatMap((a) => a.paths), d.text.replace(/\s*\n\s*/g, " ").trim()].filter(Boolean).join(" ");
    if (!text) return;
    d.att.forEach((a) => URL.revokeObjectURL(a.url));
    put(EMPTY);
    if (other) answerWith(k, null);
    else if (view === "chat") set({ pending: [...now().pending, mine] });
    const r = await send(k, other ? { other: other.n, multi: other.multi, text } : { text });
    if (r.error) { set({ pending: now().pending.filter((x) => x !== mine) }); if (!saved().text) put({ text }); }  // not sent, so not lost
    again();
  }
  async function attach(files: File[]) {
    for (const [i, f] of files.entries()) {
      setNote(`Uploading ${i + 1} of ${files.length}…`);
      try {
        const a = f.type.startsWith("video/") ? await video(at(k), f, () => setNote("Transcribing the video…")) : await photo(at(k), f);
        put({ att: [...saved().att, a] });
      } catch (e) { toast(`Couldn't send ${f.name || "that file"}: ${(e as Error).message}`); }
    }
    setNote("");
  }

  // Hold to talk: the words land in the box for you to check before Send, because these sessions can do
  // anything on the box and a mishearing shouldn't go straight in.
  const mic = useRef<MediaStream | null>(null), before = useRef(""), [deaf, setDeaf] = useState(false);
  async function listen() {
    before.current = saved().text ? saved().text + " " : "";
    try { return mic.current = await openMic(); } catch { setDeaf(true); toast("Mic unavailable. Allow it in Settings → Safari → Microphone, or type instead."); return null; }
  }
  async function heard(sound: Blob | null) {
    closeMic(mic.current);
    const { text = "" } = sound ? await hear("/transcribe", sound) : {};
    put({ text: (before.current + text).trim() }); setNote("");
  }

  const press = (key: string) => send(k, { key }).then(again), allKeys = keys || view === "term";
  return <div id="composer">
    {hits.length > 0 && <div id="tsug" role="listbox" aria-label="Commands">{hits.map((c) => <button key={c.name} role="option" aria-selected={false}
      onPointerDown={(e) => { e.preventDefault(); put({ text: `/${c.name} ` }); }}>/{c.name}{c.desc && <span>{c.desc}</span>}</button>)}</div>}
    <div className="box">
      {draft.att.length > 0 && <div id="tatt" aria-label="Images to send">{draft.att.map((a, i) => <div className="att" key={a.url}><img src={a.url} alt={`attachment ${i + 1}`} />{a.badge && <span>{a.badge}</span>}
        <button aria-label="Remove" onClick={() => { URL.revokeObjectURL(a.url); put({ att: draft.att.filter((x) => x !== a) }); }}><Icon name="close" /></button></div>)}</div>}
      <textarea id="ttext" ref={box} data-type-here rows={1} enterKeyHint="send" autoComplete="off" autoCapitalize="off" autoCorrect="off" aria-label="Message"
        placeholder={note || (other ? "Your answer…" : draft.att.length ? "Ask about it…" : "Message")} value={draft.text} onChange={(e) => put({ text: e.target.value })}
        onKeyDown={(e) => { if (e.key === "Enter" && !e.shiftKey && !e.nativeEvent.isComposing) { e.preventDefault(); submit(); } }} />
      <div className="bar">
        <button aria-label="Send an image" onClick={() => file.current!.click()}><Icon name="image" /></button>
        <input ref={file} type="file" accept="image/*,video/*" multiple hidden onChange={(e) => { const f = [...e.target.files!]; e.target.value = ""; attach(f); }} />
        {provider === "claude" && view === "chat" && <button aria-label="Keys" aria-pressed={keys} onClick={() => prefer({ keys: !keys })}><Icon name="keys" /></button>}
        {view === "chat" && chat?.mode && <select aria-label="Claude's mode" value={chat.mode} onChange={(e) => send(k, { mode: e.target.value }).then(again)}>
          {Object.entries(MODES).map(([v, name]) => <option key={v} value={v}>{name}</option>)}</select>}
        <span className="gap">{note && draft.text && note}</span>
        {view === "chat" && chat?.busy && <Act className="halt" aria-label={`Stop ${labels[provider]}`} run={() => press("Escape")}><Icon name="stop" /></Act>}
        {voice && !deaf && <Hold id="tmic" aria-label="Hold to talk" mic={listen} begin={() => setNote("Listening…")} partial={(t) => put({ text: before.current + t })} done={heard}><Icon name="mic" /></Hold>}
        {/* Sends on touch, before the keyboard closes: closing it moves the page, and on iPhone the button
            would slide out from under the finger before a normal tap registered. The click is for keyboards. */}
        <button id="tsend" className="go" aria-label="Send" disabled={!draft.text.trim() && !draft.att.length} onPointerDown={(e) => { e.preventDefault(); submit(); }} onClick={(e) => { if (!e.detail) submit(); }}><Icon name="up" /></button>
      </div>
    </div>
    {provider === "claude" && allKeys && <div id="tkeys" {...swipe}>{KEYS.filter(([key]) => view === "term" || !key.endsWith("Page")).map(([key, label, title]) =>
      <button key={key} title={title} aria-label={title} onClick={() => press(key)}>{label}</button>)}</div>}
  </div>;
}

// A photo is shrunk on the phone (longest side 1600px, JPEG, which also turns iPhone HEIC into something
// Claude reads) and saved on the box. Claude Code opens images from their path.
async function shrink(to: string, source: CanvasImageSource, w: number, h: number, max: number) {
  const by = Math.min(1, max / Math.max(w, h)), c = document.createElement("canvas");
  c.width = Math.round(w * by); c.height = Math.round(h * by);
  c.getContext("2d")!.drawImage(source, 0, 0, c.width, c.height);
  const blob = await new Promise<Blob>((ok, bad) => c.toBlob((b) => (b ? ok(b) : bad(new Error("it can't be read here"))), "image/jpeg", 0.85));
  const r = await post<{ path: string }>(to + "/upload", blob, "image/jpeg");
  if (r.error) throw new Error(r.error);
  return { path: r.path!, url: URL.createObjectURL(blob) };
}
async function photo(to: string, f: File): Promise<Attachment> {
  const img = await createImageBitmap(f), x = await shrink(to, img, img.width, img.height, 1600);
  return { paths: [x.path], url: x.url };
}
// Claude can't watch video, so a video goes as 6 evenly spaced frames plus, if it's under 200 MB, a
// transcript of its speech made on the box (where it can; it's saved here, so not for a session on another machine).
async function video(to: string, f: File, transcribing: () => void): Promise<Attachment> {
  const v = document.createElement("video"), src = URL.createObjectURL(f);
  v.muted = true; v.playsInline = true; v.preload = "auto"; v.src = src;
  await new Promise((ok, bad) => { v.onloadeddata = ok; v.onerror = () => bad(new Error("this video format can't be read here")); });
  const frames: { path: string; url: string }[] = [];
  for (let i = 0; i < 6; i++) {
    const there = new Promise((ok) => { v.onseeked = ok; });
    v.currentTime = v.duration * (i + 0.5) / 6;
    await there;
    frames.push(await shrink(to, v, v.videoWidth, v.videoHeight, 1280));
  }
  URL.revokeObjectURL(src); frames.slice(1).forEach((x) => URL.revokeObjectURL(x.url));
  let words: string | undefined;
  if (!to && now().can.voice && f.size <= 200_000_000) { transcribing(); words = (await hear("/transcribe?save=1", f)).path; }
  return { paths: [`(video ${Math.round(v.duration)}s, ${frames.length} frames${words ? ", transcript" : ""}:`, ...frames.map((x) => x.path), ...(words ? [words] : []), ")"], url: frames[0].url, badge: `▶ ${frames.length} frames` };
}
