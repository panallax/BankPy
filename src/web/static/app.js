"use strict";

// All text that comes from bank emails (merchant, concept...) is untrusted: it is only ever
// written with textContent / value, never as HTML.

const PAGE_SIZE = 50;
const euro = new Intl.NumberFormat("es-ES", { style: "currency", currency: "EUR" });
const SETTINGS_HASH = "#configuracion";
const CHECK_MS = 5000; // how often the open dashboard asks the server whether anything changed
const FULL_REFRESH_MS = 5 * 60 * 1000; // safety net: reload everything at least this often
const state = {
  bank: "",
  offset: 0,
  charts: {},
  categories: [],
  pending: false, // movements table: only charges waiting for a category
  ready: false,
  refreshing: false,
  version: null, // the server's "data version" the screen was last drawn with
  lastFull: 0,
};

const $ = (id) => document.getElementById(id);

function el(tag, props = {}, ...children) {
  const node = document.createElement(tag);
  for (const [key, value] of Object.entries(props)) {
    if (key === "class") node.className = value;
    else if (key.startsWith("on")) node.addEventListener(key.slice(2), value);
    else if (key === "role" || key.includes("-")) node.setAttribute(key, value);
    else node[key] = value;
  }
  node.append(...children);
  return node;
}

const money = (cents) => (cents === null || cents === undefined ? "—" : euro.format(cents / 100));
const pctText = (value) => `${value.toLocaleString("es-ES")}%`;
const signClass = (cents) => (cents > 0 ? "pos" : cents < 0 ? "neg" : "");

function monthLabel(key) {
  const [year, month] = key.split("-").map(Number);
  return new Date(year, month - 1, 1).toLocaleDateString("es-ES", { month: "short", year: "2-digit" });
}

// "1.234,56" or "1234.56" -> cents, or null if it is not a valid amount
function parseEuros(text) {
  let value = text.trim().replace(/\s|€/g, "");
  if (value.includes(",")) value = value.replace(/\./g, "").replace(",", ".");
  if (!/^-?\d+(\.\d{1,2})?$/.test(value)) return null;
  return Math.round(Number(value) * 100);
}

async function api(method, path, body) {
  const options = { method, headers: {}, credentials: "same-origin" };
  if (body !== undefined) {
    options.headers["Content-Type"] = "application/json";
    options.body = JSON.stringify(body);
  }
  const response = await fetch(path, options);
  if (response.status === 401 && path !== "/api/login") {
    showLogin();
    throw new Error("Sesión caducada");
  }
  const data = await response.json().catch(() => ({}));
  if (!response.ok) {
    const detail = typeof data.detail === "string" ? data.detail : "Error inesperado";
    throw new Error(detail);
  }
  return data;
}

// ---------------------------------------------------------------- login / session

function showLogin() {
  $("app-view").hidden = true;
  $("login-view").hidden = false;
  $("login-pass").value = "";
}

async function showApp(user) {
  $("login-view").hidden = true;
  $("app-view").hidden = false;
  $("whoami").textContent = user.username;
  // The version is read before the data, so a change made while loading is noticed later.
  const { version } = await api("GET", "/api/version");
  state.categories = await api("GET", "/api/categories");
  await refreshAll();
  await loadBanks();
  await loadMovements(true);
  state.version = version;
  state.lastFull = Date.now();
  state.ready = true;
  markUpdated();
  applyRoute();
}

$("login-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  $("login-error").textContent = "";
  try {
    await api("POST", "/api/login", { username: $("login-user").value, password: $("login-pass").value });
    await showApp(await api("GET", "/api/me"));
  } catch (error) {
    $("login-error").textContent = error.message;
  }
});

$("logout").addEventListener("click", async () => {
  closeMenu();
  state.ready = false;
  await api("POST", "/api/logout").catch(() => {});
  location.hash = "";
  showLogin();
});

// ---------------------------------------------------------------- user menu and pages

function closeMenu() {
  $("user-menu").hidden = true;
  $("user-button").setAttribute("aria-expanded", "false");
}

$("user-button").addEventListener("click", (event) => {
  event.stopPropagation();
  const opening = $("user-menu").hidden;
  $("user-menu").hidden = !opening;
  $("user-button").setAttribute("aria-expanded", String(opening));
  if (opening) $("menu-settings").focus();
});

document.addEventListener("click", (event) => {
  if (!$("user-menu").contains(event.target)) closeMenu();
});

document.addEventListener("keydown", (event) => {
  if (event.key === "Escape" && !$("user-menu").hidden) {
    closeMenu();
    $("user-button").focus();
  }
});

$("menu-settings").addEventListener("click", () => {
  closeMenu();
  location.hash = SETTINGS_HASH;
});

// The dashboard and the account settings are two views of the same page, chosen by the URL hash.
function applyRoute() {
  const settings = location.hash === SETTINGS_HASH;
  $("dashboard-view").hidden = settings;
  $("settings-view").hidden = !settings;
  closeMenu();
  window.scrollTo(0, 0);
  if (!settings && state.ready) pollChanges(true);
}

window.addEventListener("hashchange", applyRoute);

// ---------------------------------------------------------------- summary and accounts

async function refreshAll() {
  await Promise.all([loadSummary(), loadBalanceChart(), loadExpensesChart(), loadSavingsChart()]);
}

async function loadSummary() {
  const data = await api("GET", "/api/summary");
  $("total").textContent = money(data.total_balance_cents);
  const note = $("total-note");
  note.replaceChildren();
  if (data.accounts_without_reference) {
    note.append(
      `${data.accounts_without_reference} cuenta(s) sin saldo de referencia: no se cuentan. `,
      el("a", { href: SETTINGS_HASH, class: "inline-link" }, "Fijar saldo"),
    );
  }

  const month = data.current_month;
  $("m-income").textContent = money(month.income_cents);
  $("m-expenses").textContent = money(month.expenses_cents);
  $("m-savings").textContent = money(month.savings_cents);
  $("m-savings").className = signClass(month.savings_cents);
  const pct = month.savings_pct;
  $("m-bar").style.width = `${Math.max(0, Math.min(pct ?? 0, 100))}%`;
  $("m-goal-mark").style.left = `${month.goal_pct}%`;
  $("m-note").textContent =
    pct === null
      ? `Sin ingresos este mes todavía. Objetivo: ${month.goal_pct}%.`
      : `Has ahorrado el ${pctText(pct)} de tus ingresos (objetivo ${month.goal_pct}%).`;
  $("goal").value = data.savings_goal_pct;

  renderAccounts(data.accounts);
}

function renderAccounts(accounts) {
  const list = $("accounts");
  list.replaceChildren();
  if (!accounts.length) {
    list.append(el("li", {}, el("span", { class: "muted" }, "Las cuentas aparecerán con el primer movimiento.")));
    return;
  }
  for (const account of accounts) {
    const input = el("input", { inputMode: "decimal", placeholder: "1.234,56", required: true, "aria-label": "Saldo actual en euros" });
    const status = el("span", { class: "muted", role: "status" });
    const form = el(
      "form",
      {
        class: "inline",
        onsubmit: async (event) => {
          event.preventDefault();
          const cents = parseEuros(input.value);
          if (cents === null) {
            status.textContent = "Importe no válido.";
            return;
          }
          try {
            const result = await api("POST", `/api/accounts/${account.id}/balance`, { balance_cents: cents });
            await refreshAll();
            // The account rows were just redrawn, so the message goes in a fixed place.
            $("accounts-status").textContent =
              result.difference_cents === null
                ? "Saldo fijado."
                : result.difference_cents === 0
                  ? "Saldo actualizado: coincidía con lo calculado."
                  : `Saldo actualizado. Diferencia con lo calculado: ${money(result.difference_cents)}.`;
          } catch (error) {
            status.textContent = error.message;
          }
        },
      },
      input,
      el("button", { type: "submit" }, "Fijar saldo"),
      status,
    );
    const summary = account.balance_cents === null ? "Fijar saldo inicial" : "Corregir saldo";
    list.append(
      el(
        "li",
        {},
        el("span", {}, `${account.bank} ····${account.suffix}`),
        el("strong", { class: account.balance_cents === null ? "muted" : "" }, account.balance_cents === null ? "Sin saldo de referencia" : money(account.balance_cents)),
        el("details", { open: account.balance_cents === null }, el("summary", {}, summary), form),
      ),
    );
  }
}

$("goal-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  try {
    await api("PUT", "/api/settings", { savings_goal_pct: Number($("goal").value) });
    $("goal-status").textContent = "Guardado.";
    await refreshAll();
  } catch (error) {
    $("goal-status").textContent = error.message;
  }
});

// ---------------------------------------------------------------- charts

function cssVar(name) {
  return getComputedStyle(document.documentElement).getPropertyValue(name).trim();
}

function drawChart(id, config) {
  state.charts[id]?.destroy();
  state.charts[id] = new Chart($(id), config);
}

// Period of the balance chart: a preset ("month" = 1st of the month until today, "3m", "12m")
// is recomputed on every load so it keeps ending today; "custom" uses the two date inputs.
const MAX_RANGE_DAYS = 1830; // keep in sync with queries.MAX_RANGE_DAYS
let balanceRange = "month";

function isoDate(date) {
  const pad = (n) => String(n).padStart(2, "0");
  return `${date.getFullYear()}-${pad(date.getMonth() + 1)}-${pad(date.getDate())}`;
}

function presetRange(kind) {
  const today = new Date();
  const start = new Date(today);
  if (kind === "month") start.setDate(1);
  else {
    start.setMonth(start.getMonth() - (kind === "3m" ? 3 : 12));
    start.setDate(start.getDate() + 1);
  }
  return [isoDate(start), isoDate(today)];
}

function dayLabel(iso, withYear) {
  const [year, month, day] = iso.split("-").map(Number);
  return new Date(year, month - 1, day).toLocaleDateString(
    "es-ES",
    withYear ? { day: "numeric", month: "short", year: "2-digit" } : { day: "numeric", month: "short" },
  );
}

function setBalanceRange(kind) {
  balanceRange = kind;
  for (const button of $("balance-presets").children) {
    button.setAttribute("aria-pressed", String(button.dataset.range === kind));
  }
}

// The period shown by the balance and the expenses charts, or null while the dates are incomplete
// or wrong (a message is shown and the charts stay as they were).
function currentRange() {
  if (balanceRange !== "custom") {
    [$("balance-start").value, $("balance-end").value] = presetRange(balanceRange);
  }
  const start = $("balance-start").value;
  const end = $("balance-end").value;
  const problem =
    !start || !end
      ? ""
      : start > end
        ? "La fecha de inicio no puede ser posterior a la de fin."
        : (new Date(end) - new Date(start)) / 86400000 > MAX_RANGE_DAYS
          ? "El periodo no puede superar los 5 años."
          : "";
  $("balance-range-error").textContent = problem;
  return !start || !end || problem ? null : { start, end };
}

function reloadRange() {
  return Promise.all([loadBalanceChart(), loadExpensesChart()]).catch((error) => {
    $("balance-range-error").textContent = error.message;
  });
}

async function loadBalanceChart() {
  const range = currentRange();
  if (!range) return; // keep the chart as it is while the dates are incomplete
  const { start, end } = range;
  const { points } = await api("GET", `/api/balance-history?start=${start}&end=${end}`);
  $("balance-empty").hidden = points.length > 0;
  if (!points.length) {
    state.charts["balance-chart"]?.destroy();
    return;
  }
  const withYear = start.slice(0, 4) !== end.slice(0, 4);
  drawChart("balance-chart", {
    type: "line",
    data: {
      labels: points.map((p) => dayLabel(p.date, withYear)),
      datasets: [
        {
          label: "Saldo",
          data: points.map((p) => (p.balance_cents === null ? null : p.balance_cents / 100)),
          borderColor: cssVar("--accent"),
          backgroundColor: cssVar("--accent"),
          tension: 0.25,
          pointRadius: points.length > 45 ? 0 : 3,
          pointHoverRadius: 4,
        },
      ],
    },
    options: {
      maintainAspectRatio: false,
      interaction: { mode: "index", intersect: false },
      plugins: {
        legend: { display: false },
        tooltip: { callbacks: { label: (ctx) => euro.format(ctx.parsed.y) } },
      },
      scales: {
        x: { ticks: { maxTicksLimit: 8, maxRotation: 0 } },
        y: { ticks: { callback: (value) => euro.format(value) } },
      },
    },
  });
}

$("balance-presets").addEventListener("click", (event) => {
  const kind = event.target.dataset?.range;
  if (!kind) return;
  setBalanceRange(kind);
  reloadRange();
});

for (const id of ["balance-start", "balance-end"]) {
  $(id).addEventListener("change", () => {
    setBalanceRange("custom");
    reloadRange();
  });
}

// ---------------------------------------------------------------- expenses by category

const CATEGORY_COLORS = ["#4e79a7", "#f28e2b", "#e15759", "#76b7b2", "#59a14f", "#edc948", "#b07aa1", "#ff9da7", "#9c755f"];
const UNCLASSIFIED_COLOR = "#9aa0a6";

function categoryColor(category) {
  if (category.id === null) return UNCLASSIFIED_COLOR;
  const index = state.categories.findIndex((c) => c.id === category.id);
  return CATEGORY_COLORS[Math.max(index, 0) % CATEGORY_COLORS.length];
}

async function loadExpensesChart() {
  const range = currentRange();
  if (!range) return;
  const data = await api("GET", `/api/expenses-by-category?start=${range.start}&end=${range.end}`);
  $("expenses-period").textContent = `Del ${dayLabel(data.start, true)} al ${dayLabel(data.end, true)}: ${money(data.total_cents)}`;
  $("expenses-empty").hidden = data.categories.length > 0;
  $("expenses-pending").hidden = data.pending === 0;
  $("expenses-pending-text").textContent =
    `${data.pending} ${data.pending === 1 ? "gasto pendiente" : "gastos pendientes"} de revisar (sin clasificar o con categoría sugerida).`;
  const list = $("expenses-list");
  list.replaceChildren();
  if (!data.categories.length) {
    state.charts["expenses-chart"]?.destroy();
    return;
  }
  for (const category of data.categories) {
    const share = data.total_cents ? Math.round((category.total_cents / data.total_cents) * 100) : 0;
    const swatch = el("span", { class: "swatch" });
    swatch.style.backgroundColor = categoryColor(category);
    const details = [`${category.count} ${category.count === 1 ? "gasto" : "gastos"}`, `${share}%`];
    if (category.suggested) details.push(`${category.suggested} por confirmar`);
    list.append(
      el(
        "li",
        {},
        swatch,
        el("span", {}, category.name),
        el("span", { class: "amount" }, money(category.total_cents)),
        el("small", {}, details.join(" · ")),
      ),
    );
  }
  drawChart("expenses-chart", {
    type: "doughnut",
    data: {
      labels: data.categories.map((c) => c.name),
      datasets: [
        {
          data: data.categories.map((c) => c.total_cents / 100),
          backgroundColor: data.categories.map(categoryColor),
          borderColor: cssVar("--card"),
        },
      ],
    },
    options: {
      maintainAspectRatio: false,
      plugins: {
        legend: { display: false },
        tooltip: { callbacks: { label: (ctx) => `${ctx.label}: ${euro.format(ctx.parsed)}` } },
      },
    },
  });
}

$("review-pending").addEventListener("click", () => {
  $("only-pending").checked = true;
  state.pending = true;
  loadMovements(true);
  $("movements-card").scrollIntoView({ behavior: "smooth" });
});

$("only-pending").addEventListener("change", () => {
  state.pending = $("only-pending").checked;
  loadMovements(true);
});

async function loadSavingsChart() {
  const months = await api("GET", "/api/savings?months=12");
  const good = cssVar("--good");
  const warn = cssVar("--warn");
  drawChart("savings-chart", {
    data: {
      labels: months.map((m) => monthLabel(m.month)),
      datasets: [
        {
          type: "bar",
          label: "% ahorrado",
          data: months.map((m) => m.savings_pct),
          backgroundColor: months.map((m) => (m.goal_met ? good : warn)),
        },
        {
          type: "line",
          label: "Objetivo",
          data: months.map((m) => m.goal_pct),
          borderColor: cssVar("--text"),
          borderDash: [6, 4],
          pointRadius: 0,
        },
      ],
    },
    options: {
      maintainAspectRatio: false,
      plugins: {
        tooltip: {
          callbacks: {
            label: (ctx) => (ctx.parsed.y === null ? "Sin ingresos" : `${ctx.dataset.label}: ${pctText(ctx.parsed.y)}`),
            afterBody: (items) => {
              const month = months[items[0].dataIndex];
              return [
                `Ingresos: ${money(month.income_cents)}`,
                `Gastos: ${money(month.expenses_cents)}`,
                `Ahorro: ${money(month.savings_cents)}`,
              ];
            },
          },
        },
      },
      scales: { y: { ticks: { callback: (value) => `${value}%` } } },
    },
  });
}

// ---------------------------------------------------------------- movements

async function loadBanks() {
  const banks = await api("GET", "/api/banks");
  const tabs = $("banks");
  tabs.replaceChildren();
  for (const bank of ["", ...banks]) {
    const button = el(
      "button",
      {
        role: "tab",
        "aria-selected": String(bank === state.bank),
        onclick: async () => {
          state.bank = bank;
          for (const tab of tabs.children) tab.setAttribute("aria-selected", String(tab === button));
          await loadMovements(true);
        },
      },
      bank || "Todos",
    );
    tabs.append(button);
  }
}

// Only charges have a category. A dashed select is a suggestion guessed from the name: confirm it
// with ✓ or pick another one, and the merchant is remembered for the next time.
function categoryCell(movement, saved) {
  if (movement.amount_cents >= 0 || movement.is_transfer) return el("td", {}, "—");
  const select = el("select", { "aria-label": "Categoría" });
  select.append(el("option", { value: "", disabled: true }, "Sin clasificar"));
  for (const category of state.categories) select.append(el("option", { value: String(category.id) }, category.name));
  select.value = movement.category_id === null ? "" : String(movement.category_id);
  const save = async (categoryId) => {
    try {
      await api("PATCH", `/api/movements/${movement.id}`, { category_id: categoryId });
      select.blur();
      await pollChanges(true);
    } catch (error) {
      saved.textContent = error.message;
    }
  };
  select.addEventListener("change", () => save(Number(select.value)));
  const cell = el("td", {}, select);
  if (movement.category_source === "auto") {
    select.classList.add("suggested");
    select.title = "Categoría sugerida por el nombre: confírmala o cámbiala";
    cell.append(el("button", { type: "button", class: "confirm", title: "Confirmar la categoría sugerida", onclick: () => save(movement.category_id) }, "✓"));
  }
  return cell;
}

function movementRow(movement) {
  const saved = el("span", { class: "saved" });
  const concept = el("input", { value: movement.concept ?? "", maxLength: 200, placeholder: "Añadir concepto", "aria-label": "Concepto" });
  concept.addEventListener("change", async () => {
    try {
      await api("PATCH", `/api/movements/${movement.id}`, { concept: concept.value });
      saved.textContent = "✓";
    } catch (error) {
      saved.textContent = error.message;
    }
  });
  const transfer = el("input", { type: "checkbox", checked: movement.is_transfer, "aria-label": "Es un traspaso entre mis cuentas" });
  transfer.addEventListener("change", async () => {
    try {
      await api("PATCH", `/api/movements/${movement.id}`, { is_transfer: transfer.checked });
      await Promise.all([loadSummary(), loadSavingsChart()]);
    } catch (error) {
      transfer.checked = !transfer.checked;
      saved.textContent = error.message;
    }
  });
  return el(
    "tr",
    {},
    el("td", {}, movement.date),
    el("td", {}, `${movement.bank} ····${movement.account}`),
    el("td", {}, movement.subject ?? "—"),
    el("td", { class: "concept" }, concept, saved),
    categoryCell(movement, saved),
    el("td", { class: `num ${signClass(movement.amount_cents)}` }, money(movement.amount_cents)),
    el("td", {}, transfer),
  );
}

async function loadMovements(reset) {
  if (reset) {
    state.offset = 0;
    $("movements").replaceChildren();
  }
  const params = new URLSearchParams({ limit: PAGE_SIZE, offset: state.offset });
  if (state.bank) params.set("bank", state.bank);
  if (state.pending) params.set("pending", "true");
  const { movements, has_more: hasMore } = await api("GET", `/api/movements?${params}`);
  $("movements").append(...movements.map(movementRow));
  state.offset += movements.length;
  $("more").hidden = !hasMore;
  setMovementsEmpty();
}

function setMovementsEmpty() {
  $("movements-empty").hidden = state.offset > 0;
  $("movements-empty").textContent = state.pending ? "No hay gastos pendientes de clasificar." : "Todavía no hay movimientos.";
}

$("more").addEventListener("click", () => loadMovements(false));

// ---------------------------------------------------------------- live refresh

function markUpdated() {
  const time = new Date().toLocaleTimeString("es-ES", { hour: "2-digit", minute: "2-digit", second: "2-digit" });
  $("updated").textContent = `Actualizado ${time}`;
}

// Reload the movements already on screen. Returns false (nothing done) while the user is typing
// in one of them, so the next check tries again.
async function reloadMovements() {
  if ($("movements").contains(document.activeElement)) return false;
  const limit = Math.max(PAGE_SIZE, state.offset);
  const params = new URLSearchParams({ limit, offset: 0 });
  if (state.bank) params.set("bank", state.bank);
  if (state.pending) params.set("pending", "true");
  const { movements, has_more: hasMore } = await api("GET", `/api/movements?${params}`);
  if ($("movements").contains(document.activeElement)) return false;
  $("movements").replaceChildren(...movements.map(movementRow));
  state.offset = movements.length;
  $("more").hidden = !hasMore;
  setMovementsEmpty();
  return true;
}

// New movements arrive by email at any time (main.py writes them to the database). Instead of
// reloading everything on a timer, ask the server for a tiny "data version" and reload only
// when it differs. The settings page is left alone so a form being filled in is never redrawn.
async function pollChanges(force = false) {
  if (!state.ready || state.refreshing || document.hidden || $("dashboard-view").hidden) return;
  state.refreshing = true;
  try {
    const { version } = await api("GET", "/api/version");
    const stale = Date.now() - state.lastFull > FULL_REFRESH_MS;
    if (force || stale || version !== state.version) {
      await refreshAll();
      if (await reloadMovements()) {
        state.version = version;
        state.lastFull = Date.now();
      }
    }
    markUpdated();
  } catch {
    // retried on the next check; an expired session already showed the login
  } finally {
    state.refreshing = false;
  }
}

setInterval(() => pollChanges(), CHECK_MS);
document.addEventListener("visibilitychange", () => pollChanges());
window.addEventListener("focus", () => pollChanges());

// ---------------------------------------------------------------- start

(async () => {
  try {
    await showApp(await api("GET", "/api/me"));
  } catch {
    showLogin();
  }
})();
