// Winnipeg Rec Schedules: day and week calendar over data/schedules.json.

const CATEGORIES = [
  { id: "swim", label: "Swim" },
  { id: "fitness", label: "Fitness" },
  { id: "gym", label: "Gym & sports" },
  { id: "skate", label: "Skate" },
  { id: "track", label: "Track" },
  { id: "other", label: "Other" },
];
const FACILITY_COLORS = [
  "#2b7bd6", "#e0683a", "#2f9e5b", "#7c5cd6", "#c2417a", "#0f9aa8",
  "#b7791f", "#5468b5", "#8a5a3c", "#4d8b31", "#a33fbf", "#3f7f9e",
];
const DAY_SHORT = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"];
const STORE_KEY = "wpg-rec-schedule:v1";

const $ = (sel) => document.querySelector(sel);

// Small DOM builder: h("div.cls", {attrs}, ...children). Text is never parsed as HTML.
function h(tag, attrs = {}, ...kids) {
  const [name, ...classes] = tag.split(".");
  const el = document.createElement(name);
  if (classes.length) el.className = classes.join(" ");
  for (const [k, v] of Object.entries(attrs || {})) {
    if (v == null || v === false) continue;
    if (k === "style" && typeof v === "object") Object.assign(el.style, v);
    else if (k.startsWith("on")) el.addEventListener(k.slice(2), v);
    else if (k.startsWith("--")) el.style.setProperty(k, v);
    else el.setAttribute(k, v === true ? "" : v);
  }
  for (const kid of kids.flat()) if (kid != null && kid !== false) el.append(kid);
  return el;
}

// ---------------------------------------------------------------- dates

const iso = (d) =>
  `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`;
const fromIso = (s) => { const [y, m, d] = s.split("-").map(Number); return new Date(y, m - 1, d); };
const addDays = (d, n) => { const x = new Date(d); x.setDate(x.getDate() + n); return x; };
const dow = (d) => (d.getDay() + 6) % 7; // Monday = 0
const startOfWeek = (d) => addDays(d, -dow(d));
const today = () => { const n = new Date(); return new Date(n.getFullYear(), n.getMonth(), n.getDate()); };
const nowMinutes = () => { const n = new Date(); return n.getHours() * 60 + n.getMinutes(); };
const toMin = (hhmm) => { const [a, b] = hhmm.split(":").map(Number); return a * 60 + b; };

function fmtTime(m, withAmPm = true) {
  const hr = Math.floor(m / 60) % 24, mi = m % 60;
  const h12 = hr % 12 || 12;
  const s = mi ? `${h12}:${String(mi).padStart(2, "0")}` : `${h12}`;
  return withAmPm ? `${s} ${hr < 12 ? "am" : "pm"}` : s;
}
function fmtRange(a, b) {
  const sameHalf = (a < 720) === (b < 720) && b !== 1440;
  return `${fmtTime(a, !sameHalf)}–${fmtTime(b)}`;
}
const fmtDate = (d, opts) => d.toLocaleDateString("en-CA", opts);

// ---------------------------------------------------------------- state

const state = {
  data: null,
  facilities: [],        // [{id, name, color, ...}]
  sessions: [],          // flattened
  view: "day",
  date: today(),
  selected: new Set(),
  cats: new Set(CATEGORIES.map((c) => c.id)),
  search: "",
};

function saveState() {
  const s = { view: state.view, selected: [...state.selected], cats: [...state.cats] };
  localStorage.setItem(STORE_KEY, JSON.stringify(s));
  const params = new URLSearchParams({ view: state.view, date: iso(state.date), f: [...state.selected].join(",") });
  history.replaceState(null, "", "#" + params.toString());
}

function loadState() {
  try {
    const s = JSON.parse(localStorage.getItem(STORE_KEY) || "{}");
    if (s.view) state.view = s.view;
    if (s.selected) state.selected = new Set(s.selected);
    if (s.cats) state.cats = new Set(s.cats);
  } catch { /* ignore */ }
  const p = new URLSearchParams(location.hash.slice(1));
  if (p.get("view") === "day" || p.get("view") === "week") state.view = p.get("view");
  if (/^\d{4}-\d{2}-\d{2}$/.test(p.get("date") || "")) state.date = fromIso(p.get("date"));
  if (p.get("f")) state.selected = new Set(p.get("f").split(","));
}

// ---------------------------------------------------------------- data

function ingest(data) {
  state.data = data;
  state.facilities = data.facilities.map((f, i) => ({ ...f, color: FACILITY_COLORS[i % FACILITY_COLORS.length] }));
  const byId = Object.fromEntries(state.facilities.map((f) => [f.id, f]));
  state.sessions = [];
  for (const f of state.facilities) {
    for (const sch of f.schedules) {
      for (const s of sch.sessions) {
        state.sessions.push({
          fac: byId[f.id], sched: sch, day: s.day,
          start: toMin(s.start), end: toMin(s.end),
          activity: s.activity, area: s.area, category: s.category || "other",
        });
      }
    }
  }
  const known = new Set(state.facilities.map((f) => f.id));
  state.selected = new Set([...state.selected].filter((id) => known.has(id)));
  if (!state.selected.size) state.facilities.slice(0, 4).forEach((f) => state.selected.add(f.id));
}

/** Sessions that run at a facility on a date (ignores the activity filter). */
function sessionsOn(fac, date) {
  const d = iso(date), wd = dow(date);
  return state.sessions.filter((s) =>
    s.fac === fac && s.day === wd &&
    (!s.sched.valid_from || s.sched.valid_from <= d) &&
    (!s.sched.valid_to || d <= s.sched.valid_to));
}

const visible = (s) => s.category === "hours" || state.cats.has(s.category);

/** When the facility is open: posted hours if the PDF has them, else the union of its activities. */
function openIntervals(fac, date) {
  const all = sessionsOn(fac, date);
  const hours = all.filter((s) => s.category === "hours");
  const src = (hours.length ? hours : all).map((s) => [s.start, s.end]).sort((a, b) => a[0] - b[0]);
  const out = [];
  for (const [a, b] of src) {
    if (out.length && a <= out[out.length - 1][1]) out[out.length - 1][1] = Math.max(out[out.length - 1][1], b);
    else out.push([a, b]);
  }
  return { intervals: out, posted: hours.length > 0 };
}

function merge(sessions) {
  const out = [];
  for (const s of [...sessions].sort((a, b) => a.start - b.start)) {
    const last = out[out.length - 1];
    if (last && s.start <= last.end) { last.end = Math.max(last.end, s.end); last.items.push(s); }
    else out.push({ start: s.start, end: s.end, items: [s] });
  }
  return out;
}

function closuresOn(fac, date) {
  const d = iso(date);
  return fac.schedules.flatMap((s) => s.closures || []).filter((c) => c.date === d);
}

function statusText(fac, date) {
  const { intervals } = openIntervals(fac, date);
  if (!intervals.length) return { text: "Nothing scheduled", open: false };
  if (iso(date) === iso(today())) {
    const n = nowMinutes();
    const cur = intervals.find(([a, b]) => a <= n && n < b);
    if (cur) return { text: `Open now · until ${fmtTime(cur[1])}`, open: true };
    const next = intervals.find(([a]) => a > n);
    if (next) return { text: `Closed · opens ${fmtTime(next[0])}`, open: false };
    return { text: "Closed for the day", open: false };
  }
  return { text: intervals.map(([a, b]) => fmtRange(a, b)).join(", "), open: false };
}

// ---------------------------------------------------------------- layout helpers

/** Assign side-by-side lanes to overlapping blocks, calendar style. */
function packLanes(items) {
  items.sort((a, b) => a.start - b.start || b.end - a.end);
  let cluster = [], clusterEnd = -1;
  const flush = () => {
    const lanes = [];
    for (const it of cluster) {
      let lane = lanes.findIndex((end) => end <= it.start);
      if (lane === -1) { lane = lanes.length; lanes.push(0); }
      lanes[lane] = it.end;
      it.lane = lane;
    }
    for (const it of cluster) it.lanes = lanes.length;
  };
  for (const it of items) {
    if (it.start >= clusterEnd && cluster.length) { flush(); cluster = []; }
    cluster.push(it);
    clusterEnd = Math.max(clusterEnd, it.end);
  }
  if (cluster.length) flush();
  return items;
}

function hourRange(sessions) {
  if (!sessions.length) return [6, 22];
  const lo = Math.min(...sessions.map((s) => s.start));
  const hi = Math.max(...sessions.map((s) => s.end));
  return [Math.max(0, Math.floor(lo / 60)), Math.min(24, Math.max(Math.ceil(hi / 60), Math.floor(lo / 60) + 4))];
}

// ---------------------------------------------------------------- rendering

function render() {
  saveState();
  renderSidebar();
  renderToolbar();
  renderCalendar();
}

function renderSidebar() {
  const list = $("#fac-list");
  const q = state.search.toLowerCase();
  list.replaceChildren(...state.facilities
    .filter((f) => !q || f.name.toLowerCase().includes(q) || (f.address || "").toLowerCase().includes(q))
    .map((f) => {
      const st = statusText(f, today());
      return h("li", {}, h("label", {},
        h("input", {
          type: "checkbox", checked: state.selected.has(f.id),
          onchange: (e) => { e.target.checked ? state.selected.add(f.id) : state.selected.delete(f.id); render(); },
        }),
        h("span.swatch", { style: { background: f.color } }),
        h("span", {},
          h("span.fac-name", {}, f.name),
          h("span" + (st.open ? ".fac-state.is-open" : ".fac-state"), {}, st.text))));
    }));

  $("#cat-chips").replaceChildren(...CATEGORIES.map((c) => h("button.chip", {
    "aria-pressed": String(state.cats.has(c.id)),
    onclick: () => { state.cats.has(c.id) ? state.cats.delete(c.id) : state.cats.add(c.id); render(); },
  }, h("span.dot", { style: { background: `var(--c-${c.id})` } }), c.label)));
}

function renderToolbar() {
  document.querySelectorAll(".seg button").forEach((b) => b.setAttribute("aria-pressed", String(b.dataset.view === state.view)));
  const label = state.view === "day"
    ? fmtDate(state.date, { weekday: "long", month: "long", day: "numeric", year: "numeric" })
    : (() => {
        const a = startOfWeek(state.date), b = addDays(a, 6);
        return `${fmtDate(a, { month: "short", day: "numeric" })} – ${fmtDate(b, { month: "short", day: "numeric", year: "numeric" })}`;
      })();
  $("#range-label").textContent = label;
  $("#date-pick").value = iso(state.date);
}

/** Horizontal position: lane within a cluster, optionally inside facility slot k of F. */
function place(lane, lanes, slot = [0, 1]) {
  const [k, F] = slot;
  const w = 100 / F / lanes;
  return { left: `calc(${(k / F) * 100 + lane * w}% + 1px)`, width: `calc(${w}% - 2px)` };
}

function blockEl(s, top, height, { showFacility, slot }) {
  const color = showFacility ? s.fac.color : `var(--c-${s.category})`;
  return h("button.block", {
    style: { top: `${top}px`, height: `${Math.max(height - 2, 16)}px`, ...place(s.lane, s.lanes, slot) },
    "--c": color,
    title: `${fmtRange(s.start, s.end)} ${s.activity}${showFacility ? " · " + s.fac.name : ""}`,
    onclick: () => showDetail(s),
  },
  h("span.t", {}, fmtRange(s.start, s.end)),
  h("span.a", {}, s.activity),
  showFacility ? h("span.f", {}, s.fac.name) : (s.area ? h("span.f", {}, s.area) : null));
}

/** A window of back-to-back activities at one facility (week view). */
function windowEl(fac, date, win, px, slot) {
  const n = win.items.length;
  return h("button.block.window", {
    style: { top: `${px(win.start)}px`, height: `${Math.max(px(win.end) - px(win.start) - 2, 16)}px`, ...place(0, 1, slot) },
    "--c": fac.color,
    title: `${fac.name}\n${fmtRange(win.start, win.end)} · ${n} ${n === 1 ? "activity" : "activities"}`,
    onclick: () => showWindow(fac, date, win),
  },
  h("span.t", {}, fmtTime(win.start, true).replace(" ", "")),
  h("span.a", {}, `${n}`));
}

function showWindow(fac, date, win) {
  $("#detail-body").replaceChildren(
    h("h3", {}, fac.name),
    h("div", { style: { color: "var(--muted)" } }, `${fmtDate(date, { weekday: "long", month: "short", day: "numeric" })}, ${fmtRange(win.start, win.end)}`),
    h("ul.win-list", {}, win.items.sort((a, b) => a.start - b.start).map((s) => h("li", {},
      h("span.dot", { style: { background: `var(--c-${s.category})` } }),
      h("span.win-time", {}, fmtRange(s.start, s.end)),
      h("span", {}, s.activity, s.area ? h("span.muted", {}, ` · ${s.area}`) : null)))),
    h("p", {}, h("button.link-btn", { type: "button", onclick: () => {
      $("#detail").close(); state.view = "day"; state.date = date; render();
    } }, "Open this day →")));
  $("#detail").showModal();
}

function renderCalendar() {
  const cal = $("#cal");
  const empty = $("#empty");
  const facs = state.facilities.filter((f) => state.selected.has(f.id));
  if (!facs.length) {
    cal.replaceChildren();
    $("#cal-wrap").hidden = true;
    empty.hidden = false;
    empty.textContent = "Choose one or more facilities to see their schedules.";
    return;
  }
  $("#cal-wrap").hidden = false;
  empty.hidden = true;

  // Columns: facilities (day view) or dates (week view).
  const days = state.view === "day" ? [state.date] : [...Array(7)].map((_, i) => addDays(startOfWeek(state.date), i));
  const columns = state.view === "day"
    ? facs.map((f) => ({ fac: f, date: state.date }))
    : days.map((d) => ({ date: d }));

  const colSessions = columns.map((c) =>
    (c.fac ? sessionsOn(c.fac, c.date) : facs.flatMap((f) => sessionsOn(f, c.date)))
      .filter((s) => visible(s) && s.category !== "hours")
      .map((s) => ({ ...s })));

  const allShown = colSessions.flat();
  const bands = state.view === "day" ? facs.map((f) => openIntervals(f, state.date).intervals) : [];
  const [h0, h1] = hourRange([...allShown, ...bands.flat().map(([start, end]) => ({ start, end }))]);
  const hourPx = parseFloat(getComputedStyle(document.documentElement).getPropertyValue("--hour")) || 52;
  const px = (m) => ((m - h0 * 60) / 60) * hourPx;
  const height = (h1 - h0) * hourPx;
  const isToday = (d) => iso(d) === iso(today());

  cal.style.setProperty("--cols", columns.length);
  cal.style.setProperty("--min-col", state.view === "day" ? "170px" : `${Math.max(130, facs.length * 46)}px`);

  const heads = columns.map((c) => {
    if (c.fac) {
      const st = statusText(c.fac, c.date);
      const cl = closuresOn(c.fac, c.date);
      return h("div.head", {},
        h("div.head-title", {}, h("span.swatch", { style: { background: c.fac.color } }), h("span", { title: c.fac.name }, c.fac.name)),
        h("div" + (st.open ? ".head-sub.is-open" : ".head-sub"), {}, st.text),
        cl.length ? h("div.warn", { title: cl.map((x) => x.note).join("\n") }, "⚠ Closure listed for this date") : null);
    }
    const cl = facs.flatMap((f) => closuresOn(f, c.date).map((x) => `${f.name}: ${x.note}`));
    return h("div.head" + (isToday(c.date) ? ".today" : ""), {},
      h("div.head-title", {}, `${DAY_SHORT[dow(c.date)]} ${c.date.getDate()}`),
      h("div.head-sub", {}, fmtDate(c.date, { month: "short" })),
      cl.length ? h("div.warn", { title: cl.join("\n") }, `⚠ ${cl.length} closure${cl.length > 1 ? "s" : ""}`) : null);
  });

  const ticks = [];
  for (let hr = h0; hr <= h1; hr++) {
    if (hr === h0) continue;
    ticks.push(h("span.tick", { style: { top: `${(hr - h0) * hourPx}px` } }, fmtTime(hr * 60)));
  }
  const gutter = h("div.gutter", { style: { height: `${height}px` } }, ticks);

  // Week view: one lane per facility inside each day. With few facilities
  // there is room for each activity; otherwise show merged time windows.
  const detailed = facs.length === 1;
  const cols = columns.map((c, i) => {
    const kids = [];
    if (c.fac) {
      for (const [a, b] of bands[i]) {
        kids.push(h("div.open-band", { style: { top: `${px(a)}px`, height: `${px(b) - px(a)}px` }, title: `Open ${fmtRange(a, b)}` }));
      }
      for (const s of packLanes(colSessions[i])) {
        kids.push(blockEl(s, px(s.start), px(s.end) - px(s.start), { showFacility: false }));
      }
    } else {
      const F = facs.length;
      facs.forEach((f, k) => {
        const mine = colSessions[i].filter((s) => s.fac === f);
        if (detailed) {
          for (const s of packLanes(mine)) {
            kids.push(blockEl(s, px(s.start), px(s.end) - px(s.start), { showFacility: true, slot: [k, F] }));
          }
        } else {
          for (const win of merge(mine)) kids.push(windowEl(f, c.date, win, px, [k, F]));
        }
      });
    }
    if (isToday(c.date)) {
      const n = nowMinutes();
      if (n >= h0 * 60 && n <= h1 * 60) kids.push(h("div.now-line", { style: { top: `${px(n)}px` } }));
    }
    return h("div.col" + (isToday(c.date) && !c.fac ? ".today" : ""), { style: { height: `${height}px` } }, kids);
  });

  cal.replaceChildren(h("div.corner"), ...heads, gutter, ...cols);

  if (!allShown.length) {
    empty.hidden = false;
    empty.textContent = state.view === "day"
      ? "No drop-in times match on this day. Try another day, more facilities, or more activity types."
      : "No drop-in times match this week.";
  }
}

function showDetail(s) {
  const date = state.view === "day" ? state.date : addDays(startOfWeek(state.date), s.day);
  const sch = s.sched;
  $("#detail-body").replaceChildren(
    h("h3", {}, s.activity),
    h("div", { style: { color: "var(--muted)" } }, s.fac.name),
    h("dl", {},
      h("dt", {}, "When"), h("dd", {}, `${fmtDate(date, { weekday: "long", month: "short", day: "numeric" })}, ${fmtRange(s.start, s.end)}`),
      s.area ? [h("dt", {}, "Area"), h("dd", {}, s.area)] : null,
      h("dt", {}, "Type"), h("dd", {}, (CATEGORIES.find((c) => c.id === s.category) || { label: s.category }).label),
      s.fac.address ? [h("dt", {}, "Address"), h("dd", {}, s.fac.address)] : null,
      h("dt", {}, "Schedule"), h("dd", {}, sch.pdf_url ? h("a", { href: sch.pdf_url, target: "_blank", rel: "noopener" }, sch.title) : sch.title),
      s.fac.url ? [h("dt", {}, "Facility"), h("dd", {}, h("a", { href: s.fac.url, target: "_blank", rel: "noopener" }, "City of Winnipeg page"))] : null));
  $("#detail").showModal();
}

function renderStatus() {
  const rows = state.facilities.flatMap((f) => f.schedules.map((s) => h("tr", {},
    h("td", {}, f.name, h("br"), s.pdf_url ? h("a", { href: s.pdf_url, target: "_blank", rel: "noopener" }, s.title) : s.title),
    h("td." + s.parse.status, {}, `${s.sessions.length} times`, h("br"), s.parse.status))));
  $("#status-body").replaceChildren(
    h("p", {}, "Each schedule is read automatically. If one looks wrong, compare it with its PDF."),
    h("table", {}, h("tbody", {}, rows)));
}

// ---------------------------------------------------------------- events

function bind() {
  document.querySelectorAll(".seg button").forEach((b) => b.addEventListener("click", () => { state.view = b.dataset.view; render(); }));
  $("#prev").addEventListener("click", () => { state.date = addDays(state.date, state.view === "day" ? -1 : -7); render(); });
  $("#next").addEventListener("click", () => { state.date = addDays(state.date, state.view === "day" ? 1 : 7); render(); });
  $("#today").addEventListener("click", () => { state.date = today(); render(); scrollToNow(); });
  $("#date-pick").addEventListener("change", (e) => { if (e.target.value) { state.date = fromIso(e.target.value); render(); } });
  $("#select-all").addEventListener("click", () => { state.facilities.forEach((f) => state.selected.add(f.id)); render(); });
  $("#select-none").addEventListener("click", () => { state.selected.clear(); render(); });
  $("#fac-search").addEventListener("input", (e) => { state.search = e.target.value; renderSidebar(); });
  const sb = $("#sidebar"), tg = $("#toggle-sidebar");
  tg.addEventListener("click", () => { const o = sb.classList.toggle("open"); tg.setAttribute("aria-expanded", String(o)); });
  document.addEventListener("click", (e) => {
    if (sb.classList.contains("open") && !sb.contains(e.target) && !tg.contains(e.target)) {
      sb.classList.remove("open"); tg.setAttribute("aria-expanded", "false");
    }
  });
  document.addEventListener("keydown", (e) => {
    if (e.target.matches("input, textarea") || $("#detail").open) return;
    if (e.key === "ArrowLeft") $("#prev").click();
    else if (e.key === "ArrowRight") $("#next").click();
    else if (e.key === "t") $("#today").click();
    else if (e.key === "d") { state.view = "day"; render(); }
    else if (e.key === "w") { state.view = "week"; render(); }
  });
  // Keep "open now" and the red line current.
  setInterval(() => { renderSidebar(); renderCalendar(); }, 60_000);
}

function scrollToNow() {
  const line = document.querySelector(".now-line");
  const wrap = $("#cal-wrap");
  if (line) wrap.scrollTop = Math.max(0, line.offsetTop - wrap.clientHeight / 3);
}

async function main() {
  loadState();
  bind();
  let data;
  try {
    const r = await fetch("data/schedules.json", { cache: "no-cache" });
    data = await r.json();
  } catch (err) {
    $("#empty").hidden = false;
    $("#empty").textContent = "Couldn't load schedule data.";
    return;
  }
  ingest(data);
  $("#sample-banner").hidden = !data.sample;
  if (data.source) $("#source-link").href = data.source;
  let checked = data.generated_at;
  try {
    const r = await fetch("data/checked.json", { cache: "no-cache" });
    if (r.ok) checked = (await r.json()).checked_at || checked;
  } catch { /* optional file */ }
  const short = (s) => new Date(s).toLocaleDateString("en-CA", { month: "short", day: "numeric" });
  $("#updated").textContent = `Schedules checked ${short(checked)}`;
  $("#updated").title = `Last checked ${new Date(checked).toString()}\nLast changed ${new Date(data.generated_at).toString()}`;
  renderStatus();
  render();
  scrollToNow();
}

main();
