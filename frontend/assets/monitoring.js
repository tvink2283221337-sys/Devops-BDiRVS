import { api } from "./common.js?v=monitoring-1";

const byId = id => document.getElementById(`monitoring-${id}`);
const serviceNames = { users: "Users", catalog: "Catalog", lending: "Lending" };
const number = new Intl.NumberFormat("ru-RU", { maximumFractionDigits: 3 });
const date = new Intl.DateTimeFormat("ru-RU", { dateStyle: "short", timeStyle: "medium" });
const filters = byId("filters");
let active = false;
let summaryRequest = 0;
let logsRequest = 0;

function element(tag, text) {
  const node = document.createElement(tag);
  if (text !== undefined) node.textContent = text;
  return node;
}

function metric(value, divisor = 1) {
  return Number.isFinite(value) ? number.format(value / divisor) : "—";
}

function serviceRow(service) {
  const row = element("tr");
  const heading = element("th", serviceNames[service.service]);
  heading.scope = "row";
  const readiness = element("td");
  if (service.replicas.length) {
    const list = element("ul");
    list.className = "monitoring-replicas";
    for (const replica of service.replicas) {
      const state = replica.ready === null ? "Нет данных" : replica.ready ? "Готова" : "Не готова";
      const instance = replica.instance.replace(/^https?:\/\//, "").replace(/\/health\/ready$/, "");
      const label = element("li", `${replica.node || instance} · ${state}`);
      label.title = replica.instance;
      label.dataset.ready = replica.ready;
      list.append(label);
    }
    readiness.append(list);
  } else {
    readiness.textContent = "Нет данных";
  }
  row.append(heading, readiness, element("td", metric(service.requests_per_second)),
    element("td", metric(service.error_percent)), element("td", metric(service.p95_ms)),
    element("td", metric(service.cpu_cores)), element("td", metric(service.memory_bytes, 1024 ** 2)));
  return row;
}

function errorText(error) {
  return error.status === 403 ? "Мониторинг доступен только администратору." : "Не удалось загрузить данные мониторинга.";
}

async function loadSummary() {
  const request = ++summaryRequest;
  const message = byId("summary-status");
  const grafana = byId("grafana");
  const table = byId("table");
  const note = byId("metric-note");
  const refresh = byId("refresh");
  refresh.disabled = true;
  message.textContent = "Загружаем метрики…";
  try {
    const summary = await api("/users/monitoring/summary");
    if (request !== summaryRequest) return;
    grafana.hidden = !summary.grafana_url;
    if (summary.grafana_url) grafana.href = summary.grafana_url;
    else grafana.removeAttribute("href");
    table.hidden = note.hidden = summary.status !== "ok";
    if (summary.status === "ok") {
      byId("services").replaceChildren(...summary.services.map(serviceRow));
      message.textContent = "";
    } else {
      byId("services").replaceChildren();
      message.textContent = summary.status === "disabled" ? "Сбор метрик выключен." : "Prometheus временно недоступен.";
    }
  } catch (error) {
    if (request !== summaryRequest) return;
    table.hidden = note.hidden = grafana.hidden = true;
    grafana.removeAttribute("href");
    byId("services").replaceChildren();
    message.textContent = errorText(error);
  } finally {
    if (request === summaryRequest) refresh.disabled = false;
  }
}

function logEntry(entry) {
  const row = element("li");
  const timestamp = new Date(Number(BigInt(entry.timestamp_ns) / 1000000n));
  const time = element("time", date.format(timestamp));
  time.dateTime = timestamp.toISOString();
  const source = [entry.node, entry.container].filter(Boolean).join(" · ");
  row.append(time);
  if (source) row.append(document.createTextNode(` · ${source}`));
  row.append(element("pre", entry.line));
  return row;
}

async function loadLogs() {
  const request = ++logsRequest;
  const message = byId("logs-status");
  const list = byId("logs");
  const params = new URLSearchParams(new FormData(filters));
  const interval = filters.elements.interval.selectedOptions[0].textContent;
  list.replaceChildren();
  message.textContent = "Загружаем логи…";
  try {
    const result = await api(`/users/monitoring/logs?${params}`);
    if (request !== logsRequest) return;
    const source = `${serviceNames[params.get("service")]} · ${interval}`;
    if (result.status === "ok") {
      list.replaceChildren(...result.entries.map(logEntry));
      message.textContent = result.entries.length ? `${source} · ${result.entries.length} записей, максимум ${result.limit}.` : `${source} · За этот интервал записей нет.`;
    } else {
      message.textContent = result.status === "disabled" ? "Сбор логов выключен." : "Loki временно недоступен.";
    }
  } catch (error) {
    if (request === logsRequest) message.textContent = errorText(error);
  }
}

export function setMonitoringActive(visible) {
  if (visible === active) return;
  active = visible;
  if (active) {
    loadSummary();
    loadLogs();
  } else {
    summaryRequest++;
    logsRequest++;
    byId("services").replaceChildren();
    byId("logs").replaceChildren();
    byId("table").hidden = byId("metric-note").hidden = byId("grafana").hidden = true;
    byId("grafana").removeAttribute("href");
  }
}

byId("refresh").addEventListener("click", loadSummary);
filters.addEventListener("submit", event => { event.preventDefault(); loadLogs(); });
