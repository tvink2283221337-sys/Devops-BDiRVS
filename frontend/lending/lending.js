import { viewsFor } from "./views.js";

const byId = id => document.getElementById(id);
const sections = byId("sections");
const filters = byId("filters");
const dialog = byId("action-dialog");
const actionForm = byId("action-form");
const submitButton = byId("submit-action");
const closeButton = byId("close-action");
const roles = { reader: "Читатель", librarian: "Библиотекарь", admin: "Администратор" };
const pageSize = 10;

let common;
let actor = null;
let views = {};
let currentView = "";
let currentAction = null;
let busy = false;
let requestNumber = 0;
let page = 1;
const titles = new Map();
const pendingKeys = new Map();

function field({ name, label, options, value = "", emptyLabel, type, required, max }, prefix) {
  const container = document.createElement("div");
  container.className = "lending-field";
  const control = document.createElement(options ? "select" : type === "textarea" ? "textarea" : "input");
  control.id = `${prefix}-${name}`;
  control.name = name;
  if (options) {
    if (emptyLabel) control.append(new Option(emptyLabel, "", value === ""));
    for (const [key, text] of Object.entries(options)) control.append(new Option(text, key, key === value));
  } else if (control instanceof HTMLInputElement) {
    control.type = type || "text";
    if (type === "number") {
      control.min = "1";
      control.step = "1";
      control.max = String(max);
    }
  }
  if (!options) control.defaultValue = value;
  control.value = value;
  control.required = Boolean(required);
  const caption = document.createElement("label");
  caption.htmlFor = control.id;
  caption.textContent = label;
  container.append(caption, control);
  return container;
}

function fieldValues(form) {
  const values = {};
  for (const [name, value] of new FormData(form)) {
    const cleaned = value.trim();
    if (cleaned) values[name] = form.elements.namedItem(name).type === "number" ? Number(cleaned) : cleaned;
  }
  return values;
}

function bookCell(bookId) {
  const cell = document.createElement("span");
  const label = `Издание № ${bookId}`;
  cell.textContent = label;
  if (!titles.has(bookId)) {
    titles.set(bookId, common.api(`/catalog/books/${bookId}`)
      .then(result => result.title)
      .catch(error => {
        if (error.status !== 404) titles.delete(bookId);
        return null;
      }));
  }
  titles.get(bookId).then(title => {
    if (!title) return;
    const link = document.createElement("a");
    link.href = `/catalog/book/${bookId}`;
    link.textContent = title;
    const detail = document.createElement("span");
    detail.className = "lending-detail";
    detail.textContent = label;
    cell.replaceChildren(link, detail);
  });
  return cell;
}

function renderTable(view, items) {
  byId("rows").replaceChildren();
  const heading = view.columns.map(([name]) => {
    const th = document.createElement("th");
    th.scope = "col";
    th.setAttribute("role", "columnheader");
    th.textContent = name;
    return th;
  });
  byId("columns").replaceChildren(...heading);
  for (const item of items) {
    const row = document.createElement("tr");
    row.setAttribute("role", "row");
    for (const [name, render] of view.columns) {
      const cell = document.createElement("td");
      cell.setAttribute("role", "cell");
      const caption = document.createElement("span");
      caption.className = "lending-cell-label";
      caption.setAttribute("aria-hidden", "true");
      caption.textContent = name;
      const content = document.createElement("div");
      content.className = "lending-cell-content";
      content.append(render(item) ?? "—");
      cell.append(caption, content);
      row.append(cell);
    }
    byId("rows").append(row);
  }
  byId("table-frame").hidden = items.length === 0;
}

async function loadPage(nextPage = page) {
  const view = views[currentView];
  if (!actor || !view) return;
  const request = ++requestNumber;
  const query = new URLSearchParams({
    ...fieldValues(filters), ...view.fixed, page: nextPage, page_size: pageSize,
  });
  byId("table-frame").hidden = true;
  byId("pagination").hidden = true;
  byId("reload-list").hidden = true;
  byId("list-state").textContent = "Загрузка…";
  try {
    const result = await common.api(`${view.path}?${query}`);
    if (request !== requestNumber) return;
    const pages = Math.max(1, Math.ceil(result.total / result.page_size));
    if (nextPage > pages) return loadPage(pages);
    page = result.page;
    renderTable(view, result.items);
    byId("list-state").textContent = result.total ? `Всего записей — ${result.total}` : "Ничего не найдено.";
    byId("pagination").hidden = pages === 1;
    byId("page-count").textContent = `Страница ${page} из ${pages}`;
    byId("prev-page").disabled = page <= 1;
    byId("next-page").disabled = page >= pages;
  } catch (error) {
    if (request !== requestNumber) return;
    byId("list-state").textContent = "Ошибка: " + error.message;
    byId("reload-list").onclick = () => loadPage(nextPage);
    byId("reload-list").hidden = false;
  }
}

function mountView(focus = false) {
  if (!actor) return;
  const selected = location.hash.slice(1);
  currentView = Object.hasOwn(views, selected) ? selected : Object.keys(views)[0];
  const view = views[currentView];
  page = 1;
  for (const link of sections.querySelectorAll("a")) {
    if (link.hash === `#${currentView}`) link.setAttribute("aria-current", "page");
    else link.removeAttribute("aria-current");
  }
  byId("view-title").textContent = view.title;
  if (focus) byId("view-title").focus({ preventScroll: true });
  const primary = byId("view-action");
  primary.hidden = !view.primary;
  primary.textContent = view.primary?.label || "";
  primary.onclick = view.primary ? () => openAction(view.primary) : null;
  byId("filter-fields").replaceChildren(...view.filters.map(config => field(config, "filter")));
  filters.hidden = !view.filters.length;
  loadPage();
}

function showActionError(message) {
  const box = byId("action-error");
  box.hidden = !message;
  box.textContent = message;
}

async function loadSummary(action) {
  const area = byId("action-fields");
  area.textContent = "Загрузка…";
  try {
    const summary = await common.api(action.path);
    if (currentAction !== action) return;
    const fields = {
      active_reservations: "Активные брони",
      active_loans: "Открытые выдачи",
      overdue_loans: "Из них просрочены",
      overdue_count: "Нарушения за просрочку",
      damage_count: "Нарушения за повреждение",
    };
    const list = document.createElement("dl");
    for (const [key, description] of Object.entries(fields)) {
      const title = document.createElement("dt");
      const value = document.createElement("dd");
      title.textContent = description;
      value.textContent = summary[key];
      list.append(title, value);
    }
    area.replaceChildren(list);
  } catch (error) {
    if (currentAction !== action) return;
    area.replaceChildren();
    showActionError(error.message);
  }
}

function openAction(action) {
  if (!actor || busy || dialog.open) return;
  currentAction = action;
  byId("action-title").textContent = action.title;
  byId("action-context").hidden = !action.context;
  byId("action-context").textContent = action.context || "";
  byId("action-fields").replaceChildren(...(action.fields || []).map(config => field(config, "action")));
  showActionError("");
  submitButton.hidden = !action.method;
  submitButton.textContent = action.label;
  dialog.showModal();
  if (!action.method) loadSummary(action);
}

async function submitAction(event) {
  event.preventDefault();
  const action = currentAction;
  if (!action?.method || busy || !actor) return;
  const body = action.fields ? fieldValues(actionForm) : undefined;
  const fingerprint = JSON.stringify([action.method, action.path, body]);
  if (!pendingKeys.has(fingerprint)) pendingKeys.set(fingerprint, crypto.randomUUID());
  const idempotencyKey = pendingKeys.get(fingerprint);
  busy = true;
  submitButton.disabled = closeButton.disabled = true;
  showActionError("");
  try {
    const result = await common.api(action.path, { method: action.method, body, idempotencyKey });
    if (currentAction !== action) return;
    pendingKeys.delete(fingerprint);
    dialog.close();
    common.showMessage(typeof action.success === "function" ? action.success(result) : action.success);
    if (action.nextView && currentView !== action.nextView) location.hash = action.nextView;
    else await loadPage();
  } catch (error) {
    if (currentAction === action) showActionError(error.message);
  } finally {
    busy = false;
    submitButton.disabled = closeButton.disabled = false;
  }
}

function syncSession() {
  const user = common.getUser();
  if (actor && user && actor.id === user.id && actor.role === user.role) return;
  actor = user && Object.hasOwn(roles, user.role) ? user : null;
  requestNumber++;
  pendingKeys.clear();
  currentAction = null;
  if (dialog.open) dialog.close();
  byId("rows").replaceChildren();
  byId("sign-in").hidden = Boolean(actor);
  byId("workspace").hidden = !actor;
  if (!actor) {
    byId("session-state").textContent = "Войдите, чтобы открыть брони и выдачи.";
    byId("sign-in-link").hidden = false;
    return;
  }
  byId("account-name").textContent = [actor.first_name, actor.last_name].filter(Boolean).join(" ") || actor.username;
  byId("account-role").textContent = roles[actor.role];
  views = viewsFor(actor.role !== "reader", bookCell, openAction);
  sections.replaceChildren(...Object.entries(views).map(([name, view]) => {
    const link = document.createElement("a");
    link.href = `#${name}`;
    link.textContent = view.label;
    return link;
  }));
  mountView();
  const book = new URLSearchParams(location.search).get("add_book_id");
  if (actor.role !== "reader" && currentView === "copies" && /^[1-9]\d*$/.test(book ?? "") && Number.isSafeInteger(Number(book))) {
    const action = views.copies.primary;
    openAction({ ...action, fields: action.fields.map(field => field.name === "book_id" && Number(book) <= field.max
      ? { ...field, value: book } : field) });
    history.replaceState(null, "", "/lending#copies");
  }
}

filters.addEventListener("submit", event => { event.preventDefault(); loadPage(1); });
byId("reset-filters").addEventListener("click", () => { filters.reset(); loadPage(1); });
byId("prev-page").addEventListener("click", () => loadPage(page - 1));
byId("next-page").addEventListener("click", () => loadPage(page + 1));
actionForm.addEventListener("submit", submitAction);
closeButton.addEventListener("click", () => dialog.close());
dialog.addEventListener("cancel", event => { if (busy) event.preventDefault(); });
dialog.addEventListener("close", () => { currentAction = null; });
window.addEventListener("hashchange", () => mountView(true));

try {
  common = await import("/assets/common.js?v=appearance-2");
  await common.startPage();
  syncSession();
  document.addEventListener("library:user", syncSession);
} catch {
  byId("session-state").textContent = "Общий модуль интерфейса недоступен. Обновите страницу через шлюз проекта.";
}
