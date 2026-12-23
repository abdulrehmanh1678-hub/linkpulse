// LinkPulse dashboard. No framework, no inline code, no innerHTML with user data.
const KEY_STORE = "linkpulse.apiKey";
const PAGE_SIZE = 10;
const $ = (id) => document.getElementById(id);

const state = { key: sessionStorage.getItem(KEY_STORE), offset: 0, total: 0, query: "", selected: null };

class ApiError extends Error {
  constructor(status, message) { super(message); this.status = status; }
}

async function api(path, options = {}) {
  const res = await fetch(path, {
    ...options,
    headers: { "X-API-Key": state.key, "Content-Type": "application/json", ...(options.headers || {}) },
  });
  if (res.status === 204) return null;
  const body = await res.json().catch(() => ({}));
  if (!res.ok) throw new ApiError(res.status, describeError(body.detail) || res.statusText);
  return body;
}

function describeError(detail) {
  if (!detail) return "";
  if (typeof detail === "string") return detail;
  if (Array.isArray(detail)) return detail.map((d) => d.msg.replace(/^Value error, /, "")).join("; ");
  return JSON.stringify(detail);
}

function el(tag, props = {}, ...children) {
  const node = document.createElement(tag);
  for (const [k, v] of Object.entries(props)) {
    if (k === "class") node.className = v;
    else if (k.startsWith("on")) node.addEventListener(k.slice(2), v);
    else node.setAttribute(k, v);
  }
  for (const child of children) node.append(child);
  return node;
}

function svg(tag, attrs = {}) {
  const node = document.createElementNS("http://www.w3.org/2000/svg", tag);
  for (const [k, v] of Object.entries(attrs)) node.setAttribute(k, v);
  return node;
}

// ---- auth -----------------------------------------------------------------
async function signIn(key) {
  state.key = key;
  const me = await api("/api/me");
  sessionStorage.setItem(KEY_STORE, key);
  $("who").textContent = `${me.name} · ${me.prefix}…`;
  $("login").hidden = true;
  $("app").hidden = false;
  $("logout").hidden = false;
  await loadLinks();
}

function signOut() {
  sessionStorage.removeItem(KEY_STORE);
  location.reload();
}

$("login-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  $("login-error").textContent = "";
  try {
    await signIn($("api-key").value.trim());
  } catch (err) {
    state.key = null;
    $("login-error").textContent = err.status === 401 ? "That key was not accepted." : err.message;
  }
});
$("logout").addEventListener("click", signOut);

// ---- links ----------------------------------------------------------------
async function loadLinks() {
  const params = new URLSearchParams({ limit: PAGE_SIZE, offset: state.offset });
  if (state.query) params.set("q", state.query);
  const page = await api(`/api/links?${params}`);
  state.total = page.total;
  renderLinks(page.items);
}

function renderLinks(items) {
  const body = $("links");
  body.replaceChildren();
  for (const link of items) {
    const row = el("tr", { class: link.code === state.selected ? "selected" : "" },
      el("td", {}, el("a", { href: link.short_url, target: "_blank", rel: "noopener" }, `/${link.code}`)),
      el("td", { class: "dest", title: link.target_url }, link.title ? `${link.title} · ${link.target_url}` : link.target_url),
      el("td", { class: "num" }, String(link.click_count)),
      el("td", {}, el("span", { class: `badge ${link.status}` }, link.status.replace("_", " "))),
      el("td", {}, el("div", { class: "tools" },
        el("button", { class: "small ghost", type: "button", onclick: () => copy(link.short_url) }, "Copy"),
        el("button", { class: "small ghost", type: "button", onclick: () => showStats(link) }, "Stats"),
        el("button", { class: "small ghost", type: "button", onclick: () => toggle(link) }, link.is_active ? "Pause" : "Resume"),
        el("button", { class: "small danger", type: "button", onclick: () => remove(link) }, "Delete"),
      )),
    );
    body.append(row);
  }
  $("empty").hidden = state.total > 0;
  const page = Math.floor(state.offset / PAGE_SIZE) + 1;
  const pages = Math.max(1, Math.ceil(state.total / PAGE_SIZE));
  $("page-info").textContent = `Page ${page} of ${pages} · ${state.total} links`;
  $("prev").disabled = state.offset === 0;
  $("next").disabled = state.offset + PAGE_SIZE >= state.total;
}

async function copy(text) {
  try { await navigator.clipboard.writeText(text); flash(`Copied ${text}`); }
  catch { flash(text); }
}

function flash(message) {
  $("create-error").textContent = "";
  $("create-ok").textContent = message;
  setTimeout(() => { if ($("create-ok").textContent === message) $("create-ok").textContent = ""; }, 3000);
}

async function toggle(link) {
  await api(`/api/links/${encodeURIComponent(link.code)}`, {
    method: "PATCH", body: JSON.stringify({ is_active: !link.is_active }),
  });
  await loadLinks();
}

async function remove(link) {
  if (!confirm(`Delete /${link.code} and all of its click data?`)) return;
  await api(`/api/links/${encodeURIComponent(link.code)}`, { method: "DELETE" });
  if (state.selected === link.code) { state.selected = null; $("stats").hidden = true; }
  await loadLinks();
}

$("create-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  const form = new FormData(event.target);
  const payload = { url: form.get("url") };
  for (const field of ["alias", "title"]) if (form.get(field)) payload[field] = form.get(field);
  if (form.get("expires_at")) payload.expires_at = new Date(form.get("expires_at")).toISOString();
  if (form.get("max_clicks")) payload.max_clicks = Number(form.get("max_clicks"));
  $("create-error").textContent = "";
  try {
    const link = await api("/api/links", { method: "POST", body: JSON.stringify(payload) });
    event.target.reset();
    state.offset = 0;
    await loadLinks();
    flash(`Created ${link.short_url}`);
  } catch (err) {
    $("create-ok").textContent = "";
    $("create-error").textContent = err.message;
  }
});

let searchTimer;
$("search").addEventListener("input", (event) => {
  clearTimeout(searchTimer);
  searchTimer = setTimeout(() => { state.query = event.target.value.trim(); state.offset = 0; loadLinks(); }, 250);
});
$("prev").addEventListener("click", () => { state.offset = Math.max(0, state.offset - PAGE_SIZE); loadLinks(); });
$("next").addEventListener("click", () => { state.offset += PAGE_SIZE; loadLinks(); });

// ---- stats ----------------------------------------------------------------
async function showStats(link) {
  state.selected = link.code;
  const days = $("stats-days").value;
  const stats = await api(`/api/links/${encodeURIComponent(link.code)}/stats?days=${days}`);
  $("stats").hidden = false;
  $("stats-title").textContent = `Stats for /${link.code}`;
  $("kpi-total").textContent = stats.total_clicks;
  $("kpi-period").textContent = stats.clicks_in_period;
  $("kpi-unique").textContent = stats.unique_visitors;
  renderChart(stats.days);
  for (const key of ["referrers", "countries", "devices", "browsers"]) renderList($(`b-${key}`), stats[key]);
  // Relative paths keep the images same-origin for the CSP, whatever BASE_URL is.
  const qrBase = `/${encodeURIComponent(link.code)}`;
  $("qr").src = `${qrBase}/qr.svg?scale=6`;
  $("qr-png").href = `${qrBase}/qr.png`;
  $("qr-svg").href = `${qrBase}/qr.svg`;
  $("csv").href = "#";
  $("csv").onclick = (event) => { event.preventDefault(); downloadCsv(link.code); };
  for (const row of $("links").children) row.classList.toggle("selected", row.firstChild.textContent === `/${link.code}`);
  $("stats").scrollIntoView({ behavior: "smooth", block: "start" });
}

$("stats-days").addEventListener("change", () => {
  if (state.selected) api(`/api/links/${encodeURIComponent(state.selected)}`).then(showStats);
});

function renderList(list, rows) {
  list.replaceChildren();
  if (!rows.length) { list.append(el("li", { class: "muted" }, "No data yet")); return; }
  for (const row of rows) list.append(el("li", {}, el("span", {}, row.name), el("span", { class: "num" }, String(row.clicks))));
}

function renderChart(days) {
  const width = 720, height = 180, pad = 22;
  const max = Math.max(1, ...days.map((d) => d.clicks));
  const slot = (width - pad) / days.length;
  const root = svg("svg", { viewBox: `0 0 ${width} ${height}`, role: "img" });
  root.append(svg("line", { x1: pad, y1: height - pad, x2: width, y2: height - pad }));
  const maxLabel = svg("text", { x: 0, y: 12 }); maxLabel.textContent = String(max); root.append(maxLabel);
  days.forEach((d, i) => {
    const h = ((height - pad * 2) * d.clicks) / max;
    const bar = svg("rect", { x: pad + i * slot + slot * 0.15, y: height - pad - h, width: Math.max(1, slot * 0.7), height: h, rx: 2 });
    const tip = svg("title"); tip.textContent = `${d.date}: ${d.clicks} clicks`; bar.append(tip);
    root.append(bar);
    const every = Math.ceil(days.length / 8);
    if (i % every === 0) {
      const label = svg("text", { x: pad + i * slot, y: height - 6 }); label.textContent = d.date.slice(5); root.append(label);
    }
  });
  $("chart").replaceChildren(root);
}

async function downloadCsv(code) {
  const res = await fetch(`/api/links/${encodeURIComponent(code)}/clicks.csv`, { headers: { "X-API-Key": state.key } });
  if (!res.ok) return;
  const url = URL.createObjectURL(await res.blob());
  const a = el("a", { href: url, download: `${code}-clicks.csv` });
  document.body.append(a); a.click(); a.remove();
  URL.revokeObjectURL(url);
}

// ---- start ----------------------------------------------------------------
if (state.key) signIn(state.key).catch(() => { sessionStorage.removeItem(KEY_STORE); state.key = null; });
