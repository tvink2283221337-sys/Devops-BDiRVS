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

export function mountNavigation() {
  const nav = document.querySelector("#site-nav");
  if (!nav) return;
  function draw() {
    const links = [["Каталог", "/catalog/index.html"]];
    if (user) {
      links.push(["Кабинет", "/users/index.html#profile"]);
      links.push([user.role === "reader" ? "Мои брони и книги" : "Выдачи и брони", "/lending/index.html"]);
      if (user.role !== "reader") links.push(["Читатели", "/users/index.html#readers"]);
      if (user.role === "admin") links.push(["Пользователи", "/users/index.html#accounts"]);
    } else {
      links.push(["Войти", "/users/index.html#login"], ["Регистрация", "/users/index.html#register"]);
    }
    nav.replaceChildren(...links.map(([label, href]) => {
      const a = document.createElement("a");
      a.href = href;
      a.textContent = label;
      if (a.pathname === location.pathname && a.hash === location.hash) a.setAttribute("aria-current", "page");
      return a;
    }));
    if (user) {
      const button = document.createElement("button");
      button.type = "button";
      button.textContent = "Выйти";
      button.onclick = async () => {
        button.disabled = true;
        try { await logout(); location.assign("/"); }
        catch (error) { showMessage(error.message, true); button.disabled = false; }
      };
      nav.append(button);
    }
  }
  document.addEventListener("library:user", draw);
  window.addEventListener("hashchange", draw);
  draw();
}

export async function startPage() {
  mountNavigation();
  try { await restoreSession(); }
  catch (error) { showMessage(error.message, true); }
}
