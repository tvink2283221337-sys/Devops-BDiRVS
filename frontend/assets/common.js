let accessToken = null;
let user = null;
let generation = 0;
let refreshing = null;

export class ApiError extends Error {
  constructor(status, error = {}) {
    super(error.message || (status ? `Ошибка запроса (${status})` : "Нет связи с сервером"));
    this.status = status;
    this.code = error.code;
    this.details = error.details || {};
  }
}

function remember(session) {
  accessToken = session?.access_token || null;
  user = session?.user || null;
  if (typeof document !== "undefined") {
    document.dispatchEvent(new CustomEvent("library:user", { detail: user }));
  }
}

export function getUser() { return user; }

async function request(path, { method = "GET", body, idempotencyKey } = {}, token = null) {
  const url = new URL(path, location.origin);
  if (url.origin !== location.origin || !path.startsWith("/") || path.startsWith("//")) {
    throw new Error("Ожидается путь локального API");
  }
  const headers = { Accept: "application/json" };
  if (body !== undefined) headers["Content-Type"] = "application/json";
  if (token) headers.Authorization = `Bearer ${token}`;
  if (idempotencyKey) headers["Idempotency-Key"] = idempotencyKey;
  let response;
  try {
    response = await fetch(url, { method, headers, credentials: "same-origin", cache: "no-store",
      body: body === undefined ? undefined : JSON.stringify(body) });
  } catch {
    throw new ApiError(0);
  }
  if (response.status === 204) return null;
  let result;
  try { result = await response.json(); } catch { throw new ApiError(response.status); }
  if (!response.ok) throw new ApiError(response.status, result?.error);
  return result;
}

export function restoreSession() {
  if (refreshing) return refreshing;
  const before = generation;
  refreshing = request("/users/refresh", { method: "POST" })
    .then(session => { if (generation === before) remember(session); return user; })
    .catch(error => {
      if (error.status !== 401) throw error;
      if (generation === before) remember(null);
      return user;
    })
    .finally(() => { refreshing = null; });
  return refreshing;
}

export async function api(path, options = {}) {
  const method = (options.method || "GET").toUpperCase();
  const mutation = path.startsWith("/lending/") && ["POST", "PATCH"].includes(method);
  const attempt = { ...options, method };
  if (mutation && !attempt.idempotencyKey) attempt.idempotencyKey = crypto.randomUUID();
  const original = accessToken;
  const before = generation;
  try { return await request(path, attempt, original); }
  catch (error) {
    if (error.status !== 401 || generation !== before) throw error;
    if (original === accessToken) await restoreSession();
    if (!accessToken || generation !== before) throw error;
    return request(path, attempt, accessToken);
  }
}

export async function login(username, password) {
  if (refreshing) await refreshing;
  const session = await request("/users/login", { method: "POST", body: { username, password } });
  generation++;
  remember(session);
  return user;
}

export async function logout() {
  if (refreshing) await refreshing;
  try { await request("/users/logout", { method: "POST" }, accessToken); }
  catch (error) { if (error.status !== 401) throw error; }
  clearSession();
}

export function clearSession() {
  generation++;
  remember(null);
}

export function updateUser(updated) {
  if (user && updated.id === user.id) remember({ access_token: accessToken, user: updated });
}

export function showMessage(message, isError = false) {
  const box = document.querySelector("#notice");
  if (!box) return;
  box.textContent = message;
  box.hidden = !message;
  box.classList.toggle("error", isError);
}

function create(tag, text, className) {
  const node = document.createElement(tag);
  if (text) node.textContent = text;
  if (className) node.className = className;
  return node;
}

function link(text, href, current = false) {
  const item = create("a", text);
  item.href = href;
  if (current) item.setAttribute("aria-current", "page");
  return item;
}

export function accountReturn(value) {
  if (typeof value !== "string" || !value || value.trim() !== value || !/^\/(?:lending|catalog\/(?:staff|book\/[1-9]\d*))$/.test(value)) return null;
  return value;
}

export function loginLink(next) {
  return accountReturn(next) ? "/account?" + new URLSearchParams({ next }) + "#login" : "/account#login";
}

let shellMounted = false;

export function mountNavigation() {
  const header = document.querySelector("#site-header");
  const footer = document.querySelector("#site-footer");
  if (!header || !footer || shellMounted) return;
  shellMounted = true;

  const section = document.body.dataset.section;
  const headerInner = create("div", null, "site-width site-header-inner");
  const skip = link("К содержимому", "#main-content");
  skip.className = "skip-link";
  const main = document.querySelector("main");
  main.id = "main-content";
  main.tabIndex = -1;
  skip.addEventListener("click", event => { event.preventDefault(); main.focus(); main.scrollIntoView(); });
  const brand = link("Library Hub", "/");
  brand.className = "brand";
  const icon = create("span", "L", "brand-icon");
  icon.setAttribute("aria-hidden", "true");
  brand.prepend(icon);
  const nav = create("nav", null, "site-nav");
  nav.setAttribute("aria-label", "Основная навигация");
  const account = create("div", null, "site-account");
  const appearance = window.LibraryAppearance;
  const themeButton = create("button", null, "theme-switch secondary");
  themeButton.type = "button";
  const themeIcon = create("span", null, "theme-icon");
  themeIcon.setAttribute("aria-hidden", "true");
  const themeLabel = create("span", null, "theme-label");
  themeLabel.setAttribute("aria-hidden", "true");
  themeButton.append(themeIcon, themeLabel);

  const settings = create("button", "Внешний вид", "appearance-toggle secondary");
  settings.type = "button";
  settings.setAttribute("aria-haspopup", "dialog");
  settings.setAttribute("aria-controls", "appearance-dialog");
  const dialog = create("dialog", null, "appearance-dialog");
  dialog.id = "appearance-dialog";
  dialog.setAttribute("aria-labelledby", "appearance-heading");
  const heading = create("h2", "Внешний вид");
  heading.id = "appearance-heading";
  const note = create("p", "Настройки сохраняются в этом браузере и не меняют данные аккаунта.");
  const controls = create("div", null, "appearance-controls");
  const inputs = {};
  for (const [name, title, options] of [
    ["theme", "Тема", [["dark", "Тёмная"], ["light", "Светлая"], ["system", "Как в системе"]]],
    ["size", "Размер текста", [["normal", "Обычный"], ["large", "Крупный"], ["xlarge", "Очень крупный"]]],
    ["motion", "Анимации", [["system", "Как в системе"], ["off", "Выключены"]]],
  ]) {
    const label = create("label", title);
    const input = create("select");
    input.name = name;
    for (const [value, text] of options) input.append(new Option(text, value));
    label.append(input);
    controls.append(label);
    inputs[name] = input;
  }
  const feedbackText = create("p", null, "appearance-status");
  feedbackText.setAttribute("role", "status");
  feedbackText.hidden = true;
  const actions = create("div", null, "actions");
  const close = create("button", "Готово");
  close.type = "button";
  close.addEventListener("click", () => dialog.close());
  const reset = create("button", "Сбросить настройки", "secondary");
  reset.type = "button";
  const saved = ok => {
    feedbackText.textContent = ok ? "Настройки сохранены." : "Применено до обновления: браузер не разрешил сохранить настройки.";
    feedbackText.hidden = false;
  };
  reset.addEventListener("click", () => saved(appearance.reset()));
  controls.addEventListener("change", event => {
    if (Object.hasOwn(inputs, event.target.name)) saved(appearance.write({ [event.target.name]: event.target.value }));
  });
  actions.append(close, reset);
  dialog.append(heading, note, controls, feedbackText, actions);
  document.body.append(dialog);
  settings.addEventListener("click", () => {
    feedbackText.hidden = true;
    dialog.showModal();
    inputs.theme.focus();
  });
  dialog.addEventListener("close", () => settings.focus());

  function syncAppearance() {
    const light = document.documentElement.dataset.theme === "light";
    const label = light ? "Тёмная тема" : "Светлая тема";
    themeButton.setAttribute("aria-label", label);
    themeButton.title = label;
    themeIcon.textContent = light ? "☾" : "☀";
    themeLabel.textContent = label;
    const current = appearance.read();
    for (const name of Object.keys(inputs)) inputs[name].value = current[name];
  }
  syncAppearance();
  window.addEventListener("library:appearance", syncAppearance);
  themeButton.addEventListener("click", () => {
    appearance.write({ theme: document.documentElement.dataset.theme === "light" ? "dark" : "light" });
  });
  const feedback = create("p", null, "notice error site-width");
  feedback.hidden = true;
  feedback.setAttribute("role", "alert");
  nav.id = "site-main-navigation";
  const menu = create("button", "Меню", "site-menu-toggle secondary");
  menu.type = "button";
  menu.setAttribute("aria-controls", nav.id);
  function setMenu(open) {
    headerInner.dataset.menuOpen = String(open);
    menu.setAttribute("aria-expanded", String(open));
  }
  setMenu(false);
  menu.addEventListener("click", () => setMenu(menu.getAttribute("aria-expanded") !== "true"));
  nav.addEventListener("click", event => {
    if (!event.target.closest("a") || menu.getAttribute("aria-expanded") !== "true") return;
    if (event.ctrlKey || event.metaKey || event.shiftKey || event.altKey) return;
    setMenu(false);
    if (window.matchMedia("(max-width: 760px)").matches) menu.focus();
  });
  headerInner.addEventListener("keydown", event => {
    if (event.key === "Escape" && menu.getAttribute("aria-expanded") === "true") {
      event.preventDefault();
      setMenu(false);
      menu.focus();
    }
  });
  headerInner.append(brand, menu, nav, account);
  header.append(skip, headerInner, feedback);

  const footerInner = create("div", null, "site-width site-footer-inner");
  footerInner.append(create("strong", "Library Hub"), link("Каталог книг", "/catalog"));
  footer.append(footerInner);

  function draw() {
    const role = user?.role;
    const staff = role === "librarian" || role === "admin";
    const hash = location.hash;
    const readers = section === "account" && staff && hash === "#readers";
    const accounts = section === "account" && role === "admin" && hash === "#accounts";
    nav.replaceChildren(link("Главная", "/", section === "home"), link("Каталог", "/catalog", section === "catalog" || (section === "staff" && !staff)));
    nav.append(link(role === "reader" ? "Мои книги" : "Выдача", "/lending", section === "lending"));
    if (staff) nav.append(link("Управление каталогом", "/catalog/staff", section === "staff"), link("Читатели", "/account#readers", readers));
    if (role === "admin") nav.append(link("Пользователи", "/account#accounts", accounts));
    const loginTarget = section === "account" ? "#login" : loginLink(location.pathname);
    account.replaceChildren(themeButton, settings, link(user ? "Мой кабинет" : "Войти", user ? "/account" : loginTarget, section === "account" && !readers && !accounts));
    if (user) {
      const button = create("button", "Выйти", "secondary");
      button.type = "button";
      button.onclick = async () => {
        button.disabled = true;
        feedback.hidden = true;
        try { await logout(); location.assign("/"); }
        catch (error) {
          feedback.textContent = "Ошибка: " + error.message;
          feedback.hidden = false;
          button.disabled = false;
        }
      };
      account.append(button);
    }
  }
  document.addEventListener("library:user", draw);
  if (section === "account") window.addEventListener("hashchange", draw);
  draw();
}

export async function startPage() {
  mountNavigation();
  try { await restoreSession(); }
  catch (error) { showMessage("Ошибка: " + error.message, true); }
}
