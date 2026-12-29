// What the gateway sends (gateway/server.py; /threads is board.tree).
export type Option = { n: string; label: string; checked: boolean | null; other: boolean };
export type Menu = { text: string; options: Option[]; whole: boolean; submit: string | null; scrollable?: boolean };
export type Card = { id: string; column: string; task: string; note?: string; by?: string; closed?: boolean };
export type Agent = { id: string; name: string; state: string; light?: boolean; ended?: number };
export const labels = { claude: "Claude", codex: "Codex", opencode: "OpenCode", pi: "Pi" };
export type Provider = keyof typeof labels;
export type Missing = { session: string; title: string; where: string; machine?: string; provider: Provider };
export type Usage = { agent: Provider; remaining: number; span: string; reset: number; at: number };
export type Thread = {
  sent?: string; started?: string; duration?: number;
  model?: string; effort?: string; brotty_goal?: string;
  key: string; title: string; state: string; kids: Thread[]; cards: Card[]; meta?: string; role?: string; card?: Card | null;
  sock?: string; n?: string; session?: string; where?: string; cwd?: string; menu?: Menu | null; question?: string | null; claude?: string;
  active?: number; done?: boolean; lesson?: boolean; provider?: Provider; agent?: Agent; machine?: string; available?: Provider[];
};
export type Group = { name: string; threads: Thread[]; cards: Card[] };
export type Need = { kind: "question" | "review" | "finished"; group: string; key: string | null; card?: string | null };
export type Project = {
  name: string; dir: string; session: string; section: string | null; overview: string; last: string; last_date: string | null;
  next: string[]; next_date: string | null; log_date: string | null; stale: string | null;
};
export type Said = { role: "you" | Provider | "tool"; text: string; at?: string; started?: string; duration?: number; file?: string; edit?: { id: string; file: string; added: number; removed: number } };
export type Edit = { path: string | null; cut: boolean; hunks: Changed["hunks"] };  // path as the Diff view names it
export type Chat = {
  tag: string; messages: Said[]; queued: string[]; menu: Menu | null; busy: string | null; mode: string | null;
  draft: { text: string; history?: string | null } | null;
};
export type Changed = {
  path: string; old_path: string; status: string; added: number; removed: number; hash: number; cut: boolean; reviewed: boolean;
  hunks: { old: number; new: number; at: string; lines: string[] }[];
};
export type Talk = {  // a thread of comments; who is null when it's you
  id: string; review: string; path: string | null; side: "old" | "new"; start: number | null; end: number | null; code: string[] | null; commit: string; loose: boolean;
  resolved: boolean; forge: boolean; notes: { id: string; who: string | null; text: string; at: number; sent: boolean }[];
};
export type Review = {
  version: string; approved: boolean; reviewer?: string; assessment?: { model: string; running?: boolean; text?: string; error?: string };
  base: string; to: string; commits: { sha: string; parent: string; id: string; name: string; notes: number }[]; trunk: { base: string; name: string; notes: number } | null; files: Changed[]; more: number; threads: Talk[]; unsent: number; tag: string;
};
// A conversation found by search; `at` is when something was last said in it. Found words are between \x02 and \x03.
export type Found = { sid: string; title: string; project: string; at: string; more: number; files?: string[]; hits: { id: number; who: "you" | Provider; text: string; at: string }[] };
export type Past = Found & { messages: (Said & { id: number })[] };
export type Failed = { error?: string };

export async function post<T = object>(path: string, body: BodyInit | object = {}, type = "application/json"): Promise<Partial<T> & Failed> {
  const failed = { error: "brotty didn't answer. Try again." } as Partial<T> & Failed;
  const raw = body instanceof Blob ? body : JSON.stringify(body);
  const r = await fetch(path, { method: "POST", body: raw, headers: { "Content-Type": type, "X-Brotty": "1" } }).catch(() => null);
  return r ? r.json().catch(() => (r.ok ? {} : failed)) : failed;
}
export async function get<T>(path: string): Promise<T> {
  const r = await fetch(path);
  if (r.status === 401) location.reload();  // the login ran out, or the password changed: the reload asks for it
  if (!r.ok) throw new Error(String(r.status));
  return r.json();
}
