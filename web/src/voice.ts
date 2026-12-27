import { post } from "./api";
import { now } from "./store";

export function hush() { try { speechSynthesis.cancel(); } catch { /* captions still work without a speech engine */ } }
export function speak(text: string) {
  if (now().mode !== "voice") return;
  hush();  // newest line wins; the agent outpaces speech
  try { const u = new SpeechSynthesisUtterance(text); u.rate = 1.1; speechSynthesis.speak(u); } catch { /* as above */ }
}

/** While held: every second, the audio so far goes to the fast model and the words appear as you talk (one
    request at a time). On release, `onFinal` gets the whole recording, for the accurate model; null for a
    tap too short to be speech. */
export function record(stream: MediaStream, onPartial: (text: string) => void, onFinal: (sound: Blob | null) => void) {
  const chunks: Blob[] = [], r = new MediaRecorder(stream);
  const sound = () => new Blob(chunks, { type: r.mimeType || "application/octet-stream" });
  let busy = false, done = false;
  r.ondataavailable = async (d) => {
    chunks.push(d.data);
    if (done || busy || r.state !== "recording") return;
    busy = true;
    const res = await hear("/transcribe?partial=1", sound());
    busy = false;
    if (!done && res.text) onPartial(res.text);
  };
  r.onstop = () => { done = true; const s = sound(); onFinal(s.size < 2000 ? null : s); };
  r.start(1000);
  return r;
}
export const hear = (path: string, sound: Blob) => post<{ text: string; path: string }>(path, sound, sound.type || "application/octet-stream");
export const openMic = () => navigator.mediaDevices.getUserMedia({ audio: true });
export const closeMic = (s: MediaStream | null | undefined) => s?.getTracks().forEach((t) => t.stop());
