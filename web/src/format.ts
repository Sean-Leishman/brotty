// Claude's text and its terminal as HTML. Everything is escaped before any tag is added.
export const esc = (s: string) => s.replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[c]!);
export const plain = (t: string) => t.replace(/[*_`#]/g, "");
export const ago = (t: number) => { const m = Math.floor((Date.now() / 1000 - t) / 60); return m < 1 ? "now" : m < 60 ? `${m}m` : m < 1440 ? `${Math.floor(m / 60)}h` : `${Math.floor(m / 1440)}d`; };
const clock = new Intl.DateTimeFormat(undefined, { hour: "numeric", minute: "2-digit" });
const calendar = new Intl.DateTimeFormat(undefined, { month: "short", day: "numeric" });
export function timestamp(at?: string) {
  if (!at || !Number.isFinite(Date.parse(at))) return "";
  const d = new Date(at);
  return (d.toDateString() === new Date().toDateString() ? "" : calendar.format(d) + " · ") + clock.format(d);
}
export function duration(ms: number) {
  const s = Math.max(0, Math.floor(ms / 1000)), m = Math.floor(s / 60);
  return m >= 60 ? `${Math.floor(m / 60)}h ${m % 60}m` : m ? `${m}m ${s % 60}s` : `${s}s`;
}

const spans = (s: string) => s.replace(/`([^`]+)`/g, "<code>$1</code>")
  .replace(/\*\*([^*]+)\*\*/g, "<b>$1</b>")
  .replace(/(^|[^*\w])\*([^*\n]+)\*(?!\w)/g, "$1<i>$2</i>")
  .replace(/\[([^\]]+)\]\((https?:\/\/[^)\s]+)\)/g, '<a href="$2" target="_blank" rel="noopener">$1</a>');
export const inline = (s: string) => spans(esc(s));

/** A small Markdown renderer: headings, lists, tables, code, emphasis, links. */
export function md(src: string) {
  const out: string[] = [];
  src.split(/```[^\n]*\n?/).forEach((part, i) => {
    if (i % 2) { out.push(`<pre><code>${esc(part.replace(/\n$/, ""))}</code></pre>`); return; }
    const lines = esc(part).split("\n");
    for (let j = 0; j < lines.length; j++) {
      const l = lines[j];
      if (!l.trim()) continue;
      const h = l.match(/^(#{1,4})\s+(.*)/), li = l.match(/^\s*([-*]|\d+\.)\s+/);
      if (h) { out.push(`<h3>${spans(h[2])}</h3>`); continue; }
      if (/^\s*\|.*\|\s*$/.test(l)) {
        const rows: string[] = [];
        while (j < lines.length && /^\s*\|.*\|\s*$/.test(lines[j])) rows.push(lines[j++]);
        j--;
        const cells = (r: string) => r.trim().replace(/^\||\|$/g, "").split("|").map((c) => spans(c.trim()));
        const body = rows.filter((r) => !/^\s*\|[\s:|-]+\|\s*$/.test(r));
        out.push("<table>" + body.map((r, k) => "<tr>" + cells(r).map((c) => (k ? `<td>${c}</td>` : `<th>${c}</th>`)).join("") + "</tr>").join("") + "</table>");
        continue;
      }
      if (li) {
        const tag = /\d/.test(li[1]) ? "ol" : "ul", items: string[] = [];
        while (j < lines.length && /^\s*([-*]|\d+\.)\s+/.test(lines[j])) items.push(lines[j++].replace(/^\s*([-*]|\d+\.)\s+/, ""));
        j--;
        out.push(`<${tag}>${items.map((x) => `<li>${spans(x)}</li>`).join("")}</${tag}>`);
        continue;
      }
      const para = [l];
      while (j + 1 < lines.length && lines[j + 1].trim() && !/^(#{1,4}\s|\s*([-*]|\d+\.)\s|\s*\|)/.test(lines[j + 1])) para.push(lines[++j]);
      out.push(`<p>${spans(para.join("<br>"))}</p>`);
    }
  });
  return out.join("");
}

const BASIC = ["var(--press)", "var(--red)", "var(--green)", "var(--amber)", "var(--blue)", "var(--magenta)", "#7dcfff", "var(--fg)"];
function c256(n: number) {
  if (n < 16) return BASIC[n % 8];
  if (n >= 232) { const v = 8 + (n - 232) * 10; return `rgb(${v},${v},${v})`; }
  n -= 16; const k = [0, 95, 135, 175, 215, 255];
  return `rgb(${k[Math.floor(n / 36)]},${k[Math.floor(n / 6) % 6]},${k[n % 6]})`;
}
/** Terminal colours (16, 256 and 24-bit, bold, dim, reverse) as styled spans. */
export function ansi(text: string) {
  let st: { fg?: string; bg?: string; b?: boolean; d?: boolean; r?: boolean } = {}, html = "";
  text.replace(/\x1b\][^\x07\x1b]*(\x07|\x1b\\)/g, "").split(/\x1b\[([0-9;:]*)m/).forEach((p, i) => {
    if (i % 2) {
      const c = p.split(/[;:]/).map(Number);
      for (let k = 0; k < c.length; k++) {
        const v = c[k];
        if (v === 0) st = {};
        else if (v === 1) st.b = true; else if (v === 2) st.d = true; else if (v === 22) st.b = st.d = false;
        else if (v === 7) st.r = true; else if (v === 27) st.r = false;
        else if (v >= 30 && v <= 37) st.fg = BASIC[v - 30]; else if (v >= 90 && v <= 97) st.fg = BASIC[v - 90]; else if (v === 39) st.fg = undefined;
        else if (v >= 40 && v <= 47) st.bg = BASIC[v - 40]; else if (v === 49) st.bg = undefined;
        else if (v === 38 || v === 48) {
          const few = c[k + 1] === 5;
          st[v === 38 ? "fg" : "bg"] = few ? c256(c[k + 2]) : `rgb(${c[k + 2]},${c[k + 3]},${c[k + 4]})`;
          k += few ? 2 : 4;
        }
      }
    } else if (p) {
      const [fg, bg] = st.r ? [st.bg ?? "var(--pane)", st.fg ?? "var(--fg)"] : [st.fg, st.bg];
      const css = (fg ? `color:${fg};` : "") + (bg ? `background:${bg};` : "") + (st.b ? "font-weight:700;" : "") + (st.d ? "opacity:.6;" : "");
      html += css ? `<span style="${css}">${esc(p)}</span>` : esc(p);
    }
  });
  return html;
}
