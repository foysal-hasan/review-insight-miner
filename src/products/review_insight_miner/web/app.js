import { $, action, api as call, busy, el, say, showUser } from "/static/common.js";

const api = (path, ...rest) => call("/review-insight-miner" + path, ...rest);
const LABEL = { positive: "Praise", negative: "Complaint", neutral: "Neutral" };
const STATUS = { analysing: "Analysing", ready: "Ready", reading: "AI is reading", writing: "AI is writing", failed: "Failed" };
const BUSY = ["analysing", "reading", "writing"];
const PAGE = 50, POLL_MS = 1500;
let list = [], current = null, aspects = [], selected = null, detail = null, quotes = [], filter = "all";
let timer = 0;

function svg(tag, attributes = {}, ...children) {
  const node = document.createElementNS("http://www.w3.org/2000/svg", tag);
  for (const [k, v] of Object.entries(attributes)) node.setAttribute(k, v);
  node.append(...children);
  return node;
}
const percent = (x) => `${Math.round(x * 100)}%`;
const cap = (s) => s[0].toUpperCase() + s.slice(1);
const plural = (n, one, many = one + "s") => `${n.toLocaleString()} ${n === 1 ? one : many}`;
const soft = (textContent) => el("p", { className: "soft", textContent });

// Review sets
async function loadList(older = false) {
  const page = await api(`/sets?limit=${PAGE}` + (older ? `&before=${list.at(-1).id}` : ""));
  list = older ? [...list, ...page] : page;
  $("older").hidden = page.length < PAGE;
  renderList();
}
function renderList() {
  $("sets").replaceChildren(...list.map((s) => {
    const b = action("", () => openSet(s.id));
    b.append(el("span", { textContent: s.name }), el("small", { textContent: `${STATUS[s.status]}, ${plural(s.review_count, "review")}` }));
    if (current?.id === s.id) b.setAttribute("aria-current", "true");
    return el("li", {}, b);
  }));
  if (!list.length) $("sets").append(el("li", { className: "soft", textContent: "No reviews yet." }));
}
function showStart() {
  current = detail = null; clearTimeout(timer);
  $("start").hidden = false; $("results").hidden = $("detail").hidden = true;
  renderList();
}
async function openSet(id) {
  say("Loading…");
  try { await show(await api(`/sets/${id}`)); say(""); } catch (e) { say(e.message, true); }
}
async function show(set) {
  const name = current?.id === set.id ? detail?.name : null;
  current = set; aspects = []; detail = null; selected = null;
  $("start").hidden = true; $("results").hidden = false; $("detail").hidden = true;
  update(set);
  if (set.status === "analysing" || set.status === "failed") return;
  await moreAspects();
  const first = aspects.find((a) => a.name === name) ?? aspects[0];
  if (first) await pick(first.id, false);
}
function update(set) {
  current = set;
  list = list.map((s) => (s.id === set.id ? set : s));
  renderList(); renderSet();
  clearTimeout(timer);
  if (BUSY.includes(set.status)) follow(set.id);
}
// Work happens in the background, so look again until it is done.
function follow(id) {
  timer = setTimeout(async () => {
    try {
      const fresh = await api(`/sets/${id}`);
      if (current?.id !== id) return;
      const replaced = !BUSY.includes(fresh.status) && (current.status === "analysing" || (current.status === "reading" && !fresh.error));
      if (replaced) await show(fresh); else update(fresh);
    } catch (e) { say(e.message, true); if (current?.id === id) follow(id); }
  }, POLL_MS);
}
function headline() {
  if (current.status === "analysing") return "Reading the reviews…";
  if (current.status === "failed") return current.name;
  const worse = aspects.find((a) => a.change?.direction === "worse");
  if (worse) return `Opinions about ${worse.name} got worse`;
  const top = [...aspects].sort((a, b) => b.negative - a.negative)[0];
  return top?.negative ? `The most common complaint is ${top.name}` : `${plural(current.review_count, "review")}, no clear complaint`;
}
function notice() {
  const s = current, progress = `${s.read_count} of ${plural(s.review_count, "review")} read`;
  if (s.status === "reading") return `The AI is reading: ${progress}. You can leave this page.`;
  if (s.status === "writing") return "The AI is writing findings. This can take a minute.";
  if (s.error && s.read_count) return `The AI stopped: ${s.error} ${cap(progress)}; the next attempt continues from there.`;
  return s.error ?? "";
}
function renderSet() {
  const s = current, working = BUSY.includes(s.status);
  $("headline").textContent = headline();
  $("scope").textContent = `${s.name}: ${plural(s.review_count, "review")} from ${s.first} to ${s.last}. ${s.source === "ai" ? "Read by AI; every quote was checked against its review." : "Read with word lists, without AI."}`;
  $("notice").hidden = !notice(); $("notice").textContent = notice();
  $("body").hidden = s.status === "analysing" || s.status === "failed";
  $("brief-button").disabled = $("read-button").disabled = working;
  $("read-button").textContent = s.read_count && !working ? "Continue reading with AI" : "Re-read reviews with AI";
  $("uncovered").textContent = s.without_aspect ? `${plural(s.without_aspect, "review")} without any of these.` : "";
  $("rejected").hidden = !s.rejected.length;
  $("rejected").querySelector("summary").textContent = `${plural(s.rejected.length, "AI opinion")} failed checks and left out`;
  $("rejected").querySelector("ul").replaceChildren(...s.rejected.map((textContent) => el("li", { textContent })));
  renderBrief();
}
function renderBrief() {
  const b = current.brief; $("brief").hidden = !b;
  if (!b) return;
  $("brief").replaceChildren(el("h2", { textContent: "Findings" }), soft("Written by AI. Quotes were checked against the reviews; counts come from the analysis below. A quote proves that someone wrote it, not that the claim is a fair reading."),
    ...b.findings.map((f) => el("article", {}, el("strong", { textContent: f.claim }), soft(`${cap(f.aspect)}: ${plural(f.counts.negative, "complaint")}, ${f.counts.positive} praise, ${f.counts.mixed} mixed`),
      ...f.evidence.map((e) => el("blockquote", {}, `“${e.quote}” `, el("footer", { textContent: e.review_id }))),
      f.dropped_quotes ? soft(`${plural(f.dropped_quotes, "quote")} failed the check and was removed.`) : "", el("p", { textContent: `Next step: ${f.next_step}` }))),
    b.findings.length ? "" : el("p", { textContent: "No finding passed the checks." }),
    b.rejected.length ? el("details", {}, el("summary", { textContent: `${plural(b.rejected.length, "finding")} failed checks` }), el("ul", {}, ...b.rejected.map((textContent) => el("li", { textContent })))) : "");
}

// Aspects
async function moreAspects() {
  const id = current.id, page = await api(`/sets/${id}/aspects?limit=${PAGE}` + (aspects.length ? `&after=${aspects.at(-1).id}` : ""));
  if (current?.id !== id) return;
  aspects = [...aspects, ...page];
  $("more-aspects").hidden = page.length < PAGE;
  $("headline").textContent = headline();
  renderAspects();
}
function renderAspects() {
  const most = Math.max(1, ...aspects.flatMap((a) => [a.positive, a.negative]));
  const half = (side, n) => { const bar = el("span", { className: "bar" }); bar.style.width = `${(n / most) * 78}%`; return el("span", { className: `half ${side}` }, bar, String(n)); };
  $("aspects").replaceChildren(...aspects.map((a) => {
    const row = action("", () => pick(a.id), "aspect");
    row.append(el("b", { textContent: cap(a.name) }), el("span", { className: "bars" }, half("left", a.negative), half("right", a.positive)));
    row.setAttribute("aria-pressed", a.id === selected);
    row.setAttribute("aria-label", `${a.name}: ${plural(a.negative, "complaint")}, ${a.positive} praise, ${a.mixed} mixed, ${a.neutral} neutral`);
    return row;
  }));
  if (!aspects.length) $("aspects").append(el("p", { textContent: "The word lists found nothing in these reviews. They suit consumer electronics; the AI can find other topics." }));
}
const quotePage = (id, before) => api(`/aspects/${id}/quotes?limit=${PAGE}` + (filter === "all" ? "" : `&sentiment=${filter}`) + (before ? `&before=${before}` : ""));
async function pick(id, focus = true) {
  selected = id; filter = "all"; renderAspects();
  try {
    const [found, page] = await Promise.all([api(`/aspects/${id}`), quotePage(id)]);
    if (selected !== id) return;
    detail = found; quotes = page; renderDetail();
    if (focus) $("detail").focus({ preventScroll: innerWidth > 1000 });
  } catch (e) { say(e.message, true); }
}
async function choose(kind) {
  const id = selected; filter = kind;
  try { const page = await quotePage(id); if (selected === id && filter === kind) { quotes = page; renderDetail(); } } catch (e) { say(e.message, true); }
}
function changeText(c) {
  if (!c) return "Too few opinions in each half of the period to say whether this changed.";
  const facts = `${percent(c.before)} of ${c.before_n} opinions were complaints before ${c.since}, and ${percent(c.after)} of ${c.after_n} since. ${c.p >= 0.995 ? "" : `Chance alone would give a difference this large in ${c.p < 0.01 ? "fewer than 1" : Math.round(c.p * 100)} of 100 cases.`}`;
  return { worse: "Getting worse. ", better: "Getting better. ", steady: "No clear change. " }[c.direction] + facts;
}
function renderDetail() {
  const a = detail, n = { ...a.quote_counts, all: Object.values(a.quote_counts).reduce((x, y) => x + y, 0) };
  const filters = ["all", "negative", "positive", "neutral"].map((kind) => {
    const b = action(`${LABEL[kind] ?? "All"} (${n[kind]})`, () => choose(kind));
    b.setAttribute("aria-pressed", kind === filter); return b;
  });
  const extra = [a.mixed ? `${a.mixed} mixed` : "", a.neutral ? `${a.neutral} neutral` : "", a.rating === null ? "" : `average rating ${a.rating}`].filter(Boolean).join(", ");
  $("detail").hidden = false;
  $("detail").replaceChildren(el("h2", { textContent: cap(a.name) }), el("p", { textContent: changeText(a.change) }), extra ? soft(`Also: ${extra}.`) : "",
    el("h3", { textContent: "Reviews by month" }), chart(a), trendTable(a), el("h3", { textContent: "In their words" }), el("div", { className: "filters" }, ...filters),
    ...quotes.map((q) => el("blockquote", {}, `“${q.quote}”`, el("footer", { textContent: `${LABEL[q.sentiment]}, ${q.review_id}, ${q.date}${q.rating === null ? "" : `, ${q.rating}/5`}` }))),
    quotes.length ? "" : el("p", { textContent: "No quotes of this kind." }),
    quotes.length < n[filter] ? action("Show more quotes", moreQuotes, "link") : "");
}
const moreQuotes = (e) => busy(e.target, "Loading…", async () => {
  const id = selected, kind = filter, page = await quotePage(id, quotes.at(-1).id);
  if (selected === id && filter === kind) { quotes = [...quotes, ...page]; renderDetail(); }
});
function chart(a) {
  const W = 400, H = 200, left = 26, mid = 94, reach = 76, months = a.trend, band = (W - left) / months.length;
  const top = Math.max(1, ...months.flatMap((m) => [m.positive, m.negative])), width = Math.min(24, band * 0.6);
  const root = svg("svg", { viewBox: `0 0 ${W} ${H}`, role: "group", "aria-label": `Praise above the line and complaints below it, by month, for ${a.name}` });
  for (const [y, n] of [[mid - reach, top], [mid, 0], [mid + reach, top]]) root.append(svg("line", { x1: left, x2: W, y1: y, y2: y, class: n ? "grid" : "zero" }), svg("text", { x: left - 8, y: y + 4, "text-anchor": "end" }, String(n)));
  const every = Math.ceil(months.length / 6);
  months.forEach((m, i) => {
    const x = left + band * i + (band - width) / 2;
    const bar = (n, up) => {
      if (!n) return;
      const h = Math.max(1, (n / top) * reach - 1), r = Math.min(4, h, width / 2), s = up ? -1 : 1, base = mid + s, end = base + s * h, sweep = up ? 1 : 0;
      root.append(svg("path", { class: up ? "up" : "down", d: `M${x},${base}V${end - s * r}A${r},${r} 0 0 ${sweep} ${x + r},${end}H${x + width - r}A${r},${r} 0 0 ${sweep} ${x + width},${end - s * r}V${base}Z` }));
    };
    bar(m.positive, true); bar(m.negative, false);
    if (i % every === 0) root.append(svg("text", { x: left + band * (i + 0.5), y: H - 6, "text-anchor": "middle" }, m.month));
    root.append(hitArea(m, { x: left + band * i, y: 10, width: band, height: H - 30 }));
  });
  return root;
}
function hitArea(m, box) {
  const text = `${m.month}: ${m.positive} praise, ${plural(m.negative, "complaint")}`, tip = $("tip");
  const hit = svg("rect", { class: "hit", ...box, tabindex: 0, role: "img", "aria-label": text });
  const place = (x, y) => { tip.textContent = text; tip.hidden = false; tip.style.left = `${Math.min(x + 12, innerWidth - 230)}px`; tip.style.top = `${y + 12}px`; };
  hit.addEventListener("pointermove", (e) => place(e.clientX, e.clientY));
  hit.addEventListener("focus", () => { const b = hit.getBoundingClientRect(); place(b.left, b.top); });
  for (const event of ["pointerleave", "blur"]) hit.addEventListener(event, () => { tip.hidden = true; });
  return hit;
}
function trendTable(a) {
  return el("details", {}, el("summary", { textContent: "Show as a table" }), el("div", { className: "scroll" }, el("table", {}, el("thead", {}, el("tr", {}, ...["Month", "Praise", "Complaints", "Reviews"].map((textContent) => el("th", { textContent, scope: "col" })))),
    el("tbody", {}, ...a.trend.map((m) => el("tr", {}, ...[m.month, m.positive, m.negative, m.reviews].map((textContent) => el("td", { textContent }))))))));
}

// `busy` enables its button again at the end, so the state of both buttons is set after it.
async function startAi(button, task) {
  await busy(button, "Starting…", async () => update(await api(`/sets/${current.id}/${task}`, "POST")));
  if (current) renderSet();
}
$("brief-button").onclick = (e) => startAi(e.target, "brief");
$("read-button").onclick = (e) => startAi(e.target, "ai-read");
$("more-aspects").onclick = (e) => busy(e.target, "Loading…", moreAspects);
$("new").onclick = () => { say(""); showStart(); };
$("older").onclick = (e) => busy(e.target, "Loading…", () => loadList(true));
async function added(set) { list = [set, ...list]; await show(set); }
$("upload").onsubmit = (event) => {
  event.preventDefault();
  const form = event.target, data = new FormData(form);
  if (!data.get("name").trim()) data.set("name", data.get("reviews").name.slice(0, 100));
  busy(event.submitter, "Uploading…", async () => { await added(await api("/sets/csv", "POST", data)); form.reset(); });
};
$("sample").onclick = (e) => busy(e.target, "Adding…", async () => added(await api("/sets/sample", "POST")));
$("delete").onclick = (e) => {
  if (!confirm(`Delete “${current.name}” and its findings?`)) return;
  busy(e.target, "Deleting…", async () => { await api(`/sets/${current.id}`, "DELETE"); await start(); });
};

async function start() {
  current = null;
  await loadList();
  if (list.length) await show(await api(`/sets/${list[0].id}`)); else showStart();
}
say("Loading…");
showUser().then(start).then(() => say(""), (e) => say(e.message, true));
