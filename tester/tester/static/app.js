// Agent Studio Tester – UI without a build step.
"use strict";

const DICT = {
  cs: {
    "app.title": "Agent Studio Tester",
    "conn.title": "Připojení k Agent Studiu",
    "conn.target": "Adresa Agent Studia",
    "conn.targetHint": "Jiná budova než hlavní: přidej její adresu, např. http://localhost:8000/b/obchod. API klíč musí být z té budovy.",
    "conn.callback": "Adresa testeru pro webhooky",
    "conn.callbackHint": "Kam má Agent Studio posílat webhooky testerům (z pohledu Agent Studia; v Dockeru http://tester:8100).",
    "conn.token": "API klíč",
    "conn.tokenSet": "Uložený klíč: {hint} – nové pole ho nahradí.",
    "conn.tokenEmpty": "Vygeneruj ho v Agent Studiu: Můj účet → API klíče. Testy běží s právy jeho uživatele.",
    "conn.remember": "Zapamatovat klíč na tomto počítači (šifrovaně)",
    "conn.connect": "Uložit a ověřit",
    "conn.forget": "Zapomenout klíč",
    "conn.ok": "Připojeno jako {user} · role {role}",
    "conn.admin": "administrátor – smí vše",
    "conn.none": "Zatím nepřipojeno.",
    "conn.saved": "Připojení ověřeno",
    "groups.title": "Skupiny testů",
    "groups.all": "Vybrat vše",
    "groups.count": "{n} scénářů",
    "run.start": "Spustit vybrané",
    "run.cancel": "Zastavit",
    "run.title": "Běh {when}",
    "run.noGroups": "Vyber aspoň jednu skupinu.",
    "run.log": "Průběh",
    "run.requests": "Volání API",
    "run.nothing": "Žádné záznamy.",
    "history.title": "Historie běhů",
    "history.empty": "Zatím žádné běhy.",
    "history.delete": "Smazat",
    "status.passed": "prošlo",
    "status.failed": "selhalo",
    "status.error": "chyba",
    "status.skipped": "přeskočeno",
    "status.pending": "čeká",
    "status.running": "běží",
    "status.completed": "dokončeno",
    "status.cancelled": "zastaveno",
    "status.interrupted": "přerušeno",
    "report.open": "Report",
    "report.title": "Report běhu",
    "report.summary": "Souhrn podle skupin",
    "report.full": "Kompletní",
    "report.close": "Zavřít",
    "report.export": "Exportovat CSV",
    "report.export.groups": "Souhrn podle skupin",
    "report.export.scenarios": "Všechny scénáře",
    "report.export.endpoints": "Testovaná API (endpointy)",
    "report.export.calls": "Všechna volání API",
    "report.group": "Skupina",
    "report.scenario": "Scénář",
    "report.scenarios": "Scénáře",
    "report.status": "Výsledek",
    "report.calls": "Volání",
    "report.duration": "Čas",
    "report.total": "Celkem",
    "report.endpoints": "Testovaná API",
    "report.endpoint": "Endpoint",
    "report.method": "Metoda",
    "report.http": "HTTP stavy",
    "report.avg": "Průměr",
    "report.max": "Max",
    "report.allCalls": "Všechna volání ({n})",
    "report.message": "Zpráva",
    "report.filter": "Filtrovat…",
    "report.onlyProblems": "Jen problémy",
    "report.facts": "{scenarios} scénářů · {endpoints} endpointů · {calls} volání API",
  },
  en: {
    "app.title": "Agent Studio Tester",
    "conn.title": "Connection to Agent Studio",
    "conn.target": "Agent Studio address",
    "conn.targetHint": "A building other than the main one: add its address, e.g. http://localhost:8000/b/sales. The API key must come from that building.",
    "conn.callback": "Tester address for webhooks",
    "conn.callbackHint": "Where Agent Studio sends webhooks to the tester (as seen from Agent Studio; in Docker http://tester:8100).",
    "conn.token": "API key",
    "conn.tokenSet": "Stored key: {hint} – a new value replaces it.",
    "conn.tokenEmpty": "Generate one in Agent Studio: My account → API keys. Tests run with its user's permissions.",
    "conn.remember": "Remember the key on this computer (encrypted)",
    "conn.connect": "Save and verify",
    "conn.forget": "Forget the key",
    "conn.ok": "Connected as {user} · role {role}",
    "conn.admin": "administrator – may do everything",
    "conn.none": "Not connected yet.",
    "conn.saved": "Connection verified",
    "groups.title": "Test groups",
    "groups.all": "Select all",
    "groups.count": "{n} scenarios",
    "run.start": "Run selected",
    "run.cancel": "Stop",
    "run.title": "Run {when}",
    "run.noGroups": "Select at least one group.",
    "run.log": "Log",
    "run.requests": "API calls",
    "run.nothing": "No entries.",
    "history.title": "Run history",
    "history.empty": "No runs yet.",
    "history.delete": "Delete",
    "status.passed": "passed",
    "status.failed": "failed",
    "status.error": "error",
    "status.skipped": "skipped",
    "status.pending": "pending",
    "status.running": "running",
    "status.completed": "completed",
    "status.cancelled": "stopped",
    "status.interrupted": "interrupted",
    "report.open": "Report",
    "report.title": "Run report",
    "report.summary": "Summary by group",
    "report.full": "Complete",
    "report.close": "Close",
    "report.export": "Export CSV",
    "report.export.groups": "Summary by group",
    "report.export.scenarios": "All scenarios",
    "report.export.endpoints": "Tested APIs (endpoints)",
    "report.export.calls": "All API calls",
    "report.group": "Group",
    "report.scenario": "Scenario",
    "report.scenarios": "Scenarios",
    "report.status": "Result",
    "report.calls": "Calls",
    "report.duration": "Time",
    "report.total": "Total",
    "report.endpoints": "Tested APIs",
    "report.endpoint": "Endpoint",
    "report.method": "Method",
    "report.http": "HTTP statuses",
    "report.avg": "Average",
    "report.max": "Max",
    "report.allCalls": "All calls ({n})",
    "report.message": "Message",
    "report.filter": "Filter…",
    "report.onlyProblems": "Problems only",
    "report.facts": "{scenarios} scenarios · {endpoints} endpoints · {calls} API calls",
  },
};

let lang = localStorage.getItem("tester.lang") || (navigator.language.startsWith("cs") ? "cs" : "en");
let groups = [];
let config = null;
let currentRun = null;
let poller = null;
const open = new Set();

const $ = (id) => document.getElementById(id);
const t = (key, vars = {}) =>
  (DICT[lang][key] || key).replace(/\{(\w+)\}/g, (_, k) => (vars[k] !== undefined ? vars[k] : `{${k}}`));
const pick = (obj) => (obj ? obj[lang] || obj.en || obj.cs || "" : "");
const esc = (s) =>
  String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[c]);
const when = (iso) => (iso ? new Date(iso).toLocaleString(lang === "cs" ? "cs-CZ" : "en-GB") : "");

async function api(method, path, body) {
  const resp = await fetch(path, {
    method,
    headers: body ? { "Content-Type": "application/json" } : {},
    body: body ? JSON.stringify(body) : undefined,
  });
  if (resp.status === 204) return null;
  const data = await resp.json().catch(() => ({}));
  if (!resp.ok) throw new Error(typeof data.detail === "string" ? data.detail : JSON.stringify(data.detail || data));
  return data;
}

function toast(text, error = false) {
  const el = document.createElement("div");
  el.className = `toast${error ? " error" : ""}`;
  el.textContent = text;
  document.body.appendChild(el);
  setTimeout(() => el.remove(), error ? 6000 : 2500);
}

function translate() {
  document.documentElement.lang = lang;
  $("lang").value = lang;
  document.querySelectorAll("[data-t]").forEach((el) => (el.textContent = t(el.dataset.t)));
}

// --- connection ------------------------------------------------------------------------------------

function renderConfig() {
  $("target").value = config.target;
  $("callback").value = config.callback;
  $("remember").checked = config.remembered;
  $("tokenHint").textContent = config.has_token ? t("conn.tokenSet", { hint: config.token_hint }) : t("conn.tokenEmpty");
  $("forget").classList.toggle("hidden", !config.has_token);
  const who = $("who");
  who.classList.toggle("error", Boolean(config.error));
  if (config.error) {
    who.textContent = config.error;
  } else if (config.user) {
    const u = config.user;
    const rules = u.is_admin
      ? `<span class="badge passed">${esc(t("conn.admin"))}</span>`
      : u.rules
          .map((r) => `<span class="badge">${esc(r.area)}: ${esc(r.level)}${r.scope === "selected" ? ` (${r.ids.length})` : ""}</span>`)
          .join("");
    who.innerHTML = `${esc(t("conn.ok", { user: u.display_name || u.username, role: u.role.name }))}<div class="rules">${rules}</div>`;
  } else {
    who.textContent = t("conn.none");
  }
}

async function loadConfig() {
  config = await api("GET", "/api/config");
  renderConfig();
}

async function saveConfig(forget = false) {
  try {
    const token = $("token").value.trim();
    config = await api("PUT", "/api/config", {
      target: $("target").value,
      callback: $("callback").value,
      token: forget ? "" : token || null,
      remember: $("remember").checked,
    });
    $("token").value = "";
    renderConfig();
    if (!forget) toast(t("conn.saved"));
  } catch (e) {
    toast(e.message, true);
  }
}

// --- groups -------------------------------------------------------------------------------------------

function selectedGroups() {
  return [...document.querySelectorAll(".group input[type=checkbox]:checked")].map((el) => el.value);
}

function renderGroups() {
  const saved = JSON.parse(localStorage.getItem("tester.groups") || "null");
  $("groups").innerHTML = groups
    .map(
      (g) => `<div class="group">
        <label class="group-head">
          <input type="checkbox" value="${esc(g.id)}" ${!saved || saved.includes(g.id) ? "checked" : ""} />
          <span class="text"><strong>${esc(pick(g.title))}</strong>
            <span class="muted"> · ${esc(t("groups.count", { n: g.scenarios.length }))}</span><br />
            <span class="muted">${esc(pick(g.description))}</span></span>
        </label>
        <ul>${g.scenarios.map((s) => `<li>${esc(pick(s.title))}</li>`).join("")}</ul>
      </div>`,
    )
    .join("");
  document.querySelectorAll(".group input").forEach((el) =>
    el.addEventListener("change", () => {
      localStorage.setItem("tester.groups", JSON.stringify(selectedGroups()));
      syncAll();
    }),
  );
  syncAll();
}

function syncAll() {
  const boxes = [...document.querySelectorAll(".group input")];
  $("all").checked = boxes.length > 0 && boxes.every((b) => b.checked);
}

// --- runs ------------------------------------------------------------------------------------------------

const scenarioTitle = (id) => {
  for (const g of groups) for (const s of g.scenarios) if (s.id === id) return pick(s.title);
  return id;
};
const groupTitle = (id) => pick(groups.find((g) => g.id === id)?.title) || id;

function badge(status) {
  const spin = status === "running" ? '<span class="spin"></span> ' : "";
  return `<span class="badge ${esc(status)}">${spin}${esc(t(`status.${status}`))}</span>`;
}

function summaryBadges(summary) {
  return ["passed", "failed", "error", "skipped"]
    .filter((k) => summary[k])
    .map((k) => `<span class="badge ${k}">${summary[k]} ${esc(t(`status.${k}`))}</span>`)
    .join(" ");
}

function renderRun(run) {
  currentRun = run;
  $("current").classList.remove("hidden");
  $("runTitle").textContent = t("run.title", { when: when(run.started_at) });
  const counts = { passed: 0, failed: 0, error: 0, skipped: 0 };
  for (const r of run.results) if (counts[r.status] !== undefined) counts[r.status] += 1;
  $("runBadges").innerHTML = `${badge(run.status)} ${summaryBadges(run.status === "running" ? counts : run.summary)}`;
  const done = run.results.filter((r) => !["pending", "running"].includes(r.status)).length;
  $("bar").style.width = `${run.results.length ? (100 * done) / run.results.length : 0}%`;
  let lastGroup = null;
  $("results").innerHTML = run.results
    .map((r) => {
      const head = r.group !== lastGroup ? `<div class="group-title">${esc(groupTitle(r.group))}</div>` : "";
      lastGroup = r.group;
      const msg = r.message ? `<div class="msg${r.status === "skipped" ? " skip" : ""}">${esc(r.message)}</div>` : "";
      const detail = open.has(r.scenario) ? renderDetail(r) : "";
      return `${head}<div class="result" data-id="${esc(r.scenario)}">
        <div class="result-head">${badge(r.status)}
          <div class="name">${esc(scenarioTitle(r.scenario))} <span class="muted">${esc(r.scenario)}</span>${msg}</div>
          <span class="muted">${r.duration ? `${r.duration.toFixed(2)} s` : ""}</span></div>${detail}</div>`;
    })
    .join("");
  document.querySelectorAll(".result-head").forEach((el) =>
    el.addEventListener("click", () => {
      const id = el.parentElement.dataset.id;
      open.has(id) ? open.delete(id) : open.add(id);
      renderRun(currentRun);
    }),
  );
  const running = run.status === "running";
  document.querySelector(".report-bar").classList.toggle("hidden", running);
  $("cancel").classList.toggle("hidden", !running);
  $("start").disabled = running;
}

function renderDetail(r) {
  const log = r.log.length ? `<pre>${esc(r.log.join("\n"))}</pre>` : `<div class="muted">${esc(t("run.nothing"))}</div>`;
  const rows = r.requests
    .map(
      (q) => `<tr><td>${esc(q.method)}</td><td class="mono">${esc(q.path)}</td><td>${badgeForHttp(q.status)}</td>
        <td>${q.ms} ms</td><td class="mono">${esc((q.response || "").slice(0, 300))}</td></tr>`,
    )
    .join("");
  const table = rows
    ? `<div class="scroll"><table><tbody>${rows}</tbody></table></div>`
    : `<div class="muted">${esc(t("run.nothing"))}</div>`;
  return `<div class="detail"><strong>${esc(t("run.log"))}</strong>${log}<strong>${esc(t("run.requests"))}</strong>${table}</div>`;
}

function badgeForHttp(code) {
  const cls = code < 300 ? "passed" : code < 500 ? "skipped" : "failed";
  return `<span class="badge ${cls}">${code}</span>`;
}

async function showRun(id) {
  clearInterval(poller);
  if (!currentRun || currentRun.id !== id) $("report").classList.add("hidden");
  const run = await api("GET", `/api/runs/${id}`);
  renderRun(run);
  if (run.status === "running") {
    poller = setInterval(async () => {
      const next = await api("GET", `/api/runs/${id}`).catch(() => null);
      if (!next) return;
      renderRun(next);
      if (next.status !== "running") {
        clearInterval(poller);
        loadHistory();
      }
    }, 1000);
  }
}

async function loadHistory() {
  const runs = await api("GET", "/api/runs");
  $("runs").innerHTML = runs.length
    ? runs
        .map(
          (r) => `<div class="run-row" data-id="${esc(r.id)}">
            <span class="when">${esc(when(r.started_at))}</span>${badge(r.status)}
            <span class="muted">${esc(r.user)} · ${esc(r.groups.map(groupTitle).join(", "))}</span>
            <span class="spacer"></span>${summaryBadges(r.summary)}
            <button class="small ghost" data-delete="${esc(r.id)}">${esc(t("history.delete"))}</button></div>`,
        )
        .join("")
    : `<div class="muted">${esc(t("history.empty"))}</div>`;
  document.querySelectorAll(".run-row").forEach((el) =>
    el.addEventListener("click", (e) => {
      const del = e.target.dataset.delete;
      if (del) {
        e.stopPropagation();
        api("DELETE", `/api/runs/${del}`)
          .then(loadHistory)
          .catch((err) => toast(err.message, true));
        return;
      }
      showRun(el.dataset.id);
    }),
  );
  const running = runs.find((r) => r.status === "running");
  if (running && (!currentRun || currentRun.id !== running.id)) showRun(running.id);
}

async function start() {
  const chosen = selectedGroups();
  if (!chosen.length) return toast(t("run.noGroups"), true);
  try {
    const run = await api("POST", "/api/runs", { groups: chosen });
    open.clear();
    await showRun(run.id);
    loadHistory();
  } catch (e) {
    toast(e.message, true);
  }
}

// --- report ------------------------------------------------------------------------------------------------

let report = null;
let reportView = "summary";
let reportFilter = "";
let onlyProblems = false;

async function openReport() {
  if (!currentRun) return;
  report = await api("GET", `/api/runs/${currentRun.id}/report?lang=${lang}`).catch((e) => toast(e.message, true));
  if (!report) return;
  $("report").classList.remove("hidden");
  renderReport();
  $("report").scrollIntoView({ behavior: "smooth", block: "start" });
}

const table = (head, rows) =>
  `<div class="scroll"><table class="report-table"><thead><tr>${head.map((h) => `<th>${esc(h)}</th>`).join("")}</tr></thead><tbody>${rows.join("")}</tbody></table></div>`;

function renderReport() {
  document.querySelectorAll("#report .tabs button").forEach((b) => b.classList.toggle("active", b.dataset.view === reportView));
  const s = report.summary;
  const facts = `<p class="muted">${esc(report.run.target)} · ${esc(report.run.user)} · ${esc(when(report.run.started_at))}${report.run.app_version ? ` · v${esc(report.run.app_version)}` : ""}<br />${esc(t("report.facts", s))}</p><div class="report-badges">${summaryBadges(s)}</div>`;
  const groupRows = report.groups.map(
    (g) => `<tr><td>${esc(g.title)}</td><td>${g.scenarios}</td><td>${g.passed}</td><td>${g.failed}</td><td>${g.error}</td><td>${g.skipped}</td><td>${g.calls}</td><td>${g.duration.toFixed(2)} s</td></tr>`,
  );
  groupRows.push(
    `<tr class="total"><td>${esc(t("report.total"))}</td><td>${s.scenarios}</td><td>${s.passed}</td><td>${s.failed}</td><td>${s.error}</td><td>${s.skipped}</td><td>${s.calls}</td><td>${report.groups.reduce((a, g) => a + g.duration, 0).toFixed(2)} s</td></tr>`,
  );
  const groupsTable = table(
    [t("report.group"), t("report.scenarios"), t("status.passed"), t("status.failed"), t("status.error"), t("status.skipped"), t("report.calls"), t("report.duration")],
    groupRows,
  );
  if (reportView === "summary") {
    $("reportBody").innerHTML = facts + groupsTable;
    return;
  }
  const needle = reportFilter.trim().toLowerCase();
  const match = (...xs) => !needle || xs.some((x) => String(x ?? "").toLowerCase().includes(needle));
  const bad = (st) => ["failed", "error"].includes(st);
  const scenarios = report.scenarios.filter((r) => (!onlyProblems || bad(r.status)) && match(r.title, r.scenario, r.group_title, r.message));
  const endpoints = report.endpoints.filter((e) => (!onlyProblems || e.server_error) && match(e.method, e.endpoint));
  const calls = report.calls.filter((c) => (!onlyProblems || c.status >= 500 || bad(c.scenario_status)) && match(c.method, c.path, c.scenario));
  const controls = `<div class="row report-controls"><input id="reportFilter" placeholder="${esc(t("report.filter"))}" value="${esc(reportFilter)}" />
    <label class="check"><input type="checkbox" id="onlyProblems" ${onlyProblems ? "checked" : ""} /> ${esc(t("report.onlyProblems"))}</label></div>`;
  const scenarioTable = table(
    [t("report.group"), t("report.scenario"), t("report.status"), t("report.message"), t("report.calls"), t("report.duration")],
    scenarios.map(
      (r) => `<tr><td>${esc(r.group_title)}</td><td>${esc(r.title)}<div class="muted mono">${esc(r.scenario)}</div></td><td>${badge(r.status)}</td><td>${esc(r.message)}</td><td>${r.calls}</td><td>${r.duration.toFixed(2)} s</td></tr>`,
    ),
  );
  const endpointTable = table(
    [t("report.method"), t("report.endpoint"), t("report.calls"), t("report.http"), t("report.avg"), t("report.max"), t("report.scenarios")],
    endpoints.map(
      (e) => `<tr><td>${esc(e.method)}</td><td class="mono">${esc(e.endpoint)}</td><td>${e.calls}</td><td>${Object.entries(e.statuses).map(([c, n]) => `${badgeForHttp(Number(c))}×${n}`).join(" ")}</td><td>${e.avg_ms} ms</td><td>${e.max_ms} ms</td><td class="muted small">${esc(e.scenarios.join(", "))}</td></tr>`,
    ),
  );
  const callTable = table(
    [t("report.scenario"), t("report.method"), "Path", "HTTP", "ms"],
    calls.map(
      (c) => `<tr><td class="mono">${esc(c.scenario)}</td><td>${esc(c.method)}</td><td class="mono">${esc(c.path)}</td><td>${badgeForHttp(c.status)}</td><td>${c.ms}</td></tr>`,
    ),
  );
  $("reportBody").innerHTML = `${facts}${controls}<h3>${esc(t("report.summary"))}</h3>${groupsTable}<h3>${esc(t("report.scenarios"))} (${scenarios.length})</h3>${scenarioTable}<h3>${esc(t("report.endpoints"))} (${endpoints.length})</h3>${endpointTable}<details><summary><strong>${esc(t("report.allCalls", { n: calls.length }))}</strong></summary>${callTable}</details>`;
  const input = $("reportFilter");
  input.addEventListener("input", (e) => {
    reportFilter = e.target.value;
    const pos = e.target.selectionStart;
    renderReport();
    const again = $("reportFilter");
    again.focus();
    again.setSelectionRange(pos, pos);
  });
  $("onlyProblems").addEventListener("change", (e) => {
    onlyProblems = e.target.checked;
    renderReport();
  });
}

function exportCsv() {
  if (!currentRun) return;
  const kind = $("exportKind").value;
  const sep = encodeURIComponent($("exportSep").value);
  window.location.href = `/api/runs/${currentRun.id}/export.csv?kind=${kind}&lang=${lang}&delimiter=${sep}`;
}

// --- wiring ------------------------------------------------------------------------------------------------

$("lang").addEventListener("change", (e) => {
  lang = e.target.value;
  localStorage.setItem("tester.lang", lang);
  translate();
  renderConfig();
  renderGroups();
  if (currentRun) renderRun(currentRun);
  if (report && !$("report").classList.contains("hidden")) openReport();
  loadHistory();
});
$("connect").addEventListener("click", () => saveConfig());
$("forget").addEventListener("click", () => saveConfig(true));
$("all").addEventListener("change", (e) => {
  document.querySelectorAll(".group input").forEach((b) => (b.checked = e.target.checked));
  localStorage.setItem("tester.groups", JSON.stringify(selectedGroups()));
});
$("start").addEventListener("click", start);
$("showReport").addEventListener("click", openReport);
$("closeReport").addEventListener("click", () => $("report").classList.add("hidden"));
$("export").addEventListener("click", exportCsv);
document.querySelectorAll("#report .tabs button").forEach((b) =>
  b.addEventListener("click", () => {
    reportView = b.dataset.view;
    if (report) renderReport();
  }),
);
$("cancel").addEventListener("click", () => currentRun && api("POST", `/api/runs/${currentRun.id}/cancel`));

(async () => {
  translate();
  groups = await api("GET", "/api/groups");
  renderGroups();
  await loadConfig();
  await loadHistory();
})();
