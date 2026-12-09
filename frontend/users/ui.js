import { accountReturn, api, clearSession, getUser, login, showMessage, startPage, updateUser } from "../assets/common.js?v=header-1";
import { setMonitoringActive } from "../assets/monitoring.js?v=header-1";

const $ = selector => document.querySelector(selector);
const roles = { reader: "Читатель", librarian: "Библиотекарь", admin: "Администратор" };
const search = $("#search");
let page = 1;
let requestNumber = 0;
let view = "";

for (const slot of document.querySelectorAll("[data-profile-fields]")) {
  slot.append($("#fields").content.cloneNode(true));
}
function roleOptions(select) {
  for (const [value, name] of Object.entries(roles)) select.add(new Option(name, value));
}
roleOptions(search.elements.role);

function node(tag, text) {
  const element = document.createElement(tag);
  element.textContent = text;
  return element;
}

function formData(form) {
  const data = Object.fromEntries(new FormData(form));
  for (const field of ["middle_name", "phone"]) {
    if (data[field] === "") data[field] = null;
  }
  return data;
}

function onSubmit(id, action) {
  const form = $(id);
  form.addEventListener("submit", async event => {
    event.preventDefault();
    const button = event.submitter;
    if (button) button.disabled = true;
    showMessage("");
    try { await action(formData(form), form); }
    catch (error) { showMessage("Ошибка: " + error.message, true); }
    finally { if (button) button.disabled = false; }
  });
}
onSubmit("#login", async (data, form) => {
  const user = await login(data.username, data.password);
  form.reset();
  const next = accountReturn(new URLSearchParams(location.search).get("next"));
  if (next) location.assign(next);
  else if (location.hash === "#monitoring" && user.role === "admin") await render();
  else location.hash = "profile";
});
onSubmit("#register", async (data, form) => {
  await api("/users/register", { method: "POST", body: data });
  form.reset();
  $("#login").elements.username.value = data.username;
  location.hash = "login";
  showMessage("Аккаунт создан. Войдите со своим паролем.");
});
onSubmit("#profile", async data => {
  const changed = Object.fromEntries(Object.entries(data).filter(([key, value]) => value !== getUser()[key]));
  if (Object.keys(changed).length) updateUser(await api("/users/me", { method: "PATCH", body: changed }));
  showMessage("Сохранено: данные профиля обновлены.");
});
onSubmit("#password", async (data, form) => {
  await api("/users/me/password", { method: "POST", body: data });
  clearSession();
  form.reset();
  location.hash = "login";
  showMessage("Пароль изменён. Войдите снова.");
});

async function manage(user, url, options) {
  const updated = await api(url, options);
  if (user.id === getUser()?.id && (updated.role !== user.role || !updated.is_active)) {
    clearSession();
    location.hash = "login";
    showMessage("Права изменены. Войдите снова.");
  } else {
    await directory();
  }
}

function button(label, action) {
  const control = node("button", label);
  control.type = "button";
  control.className = "secondary";
  control.onclick = async () => {
    control.disabled = true;
    try { await action(); } catch (e) { showMessage(e.message, true); }
    finally { control.disabled = false; }
  };
  return control;
}

function card(user) {
  const article = document.createElement("article");
  article.className = "card";
  article.append(node("h2", [user.last_name, user.first_name, user.middle_name].filter(Boolean).join(" ")));
  article.append(node("p", `${user.username} · ${roles[user.role]} · ${user.archived_at ? "В архиве" : user.is_active ? "Активен" : "Заблокирован"}`));
  article.append(node("p", [user.email, user.phone].filter(Boolean).join(" · ")));
  if (view !== "accounts" || user.archived_at) return article;
  const controls = document.createElement("div");
  controls.className = "actions";
  const role = document.createElement("select");
  role.setAttribute("aria-label", `Роль пользователя ${user.username}`);
  roleOptions(role);
  role.value = user.role;
  const url = `/users/${user.id}`;
  controls.append(role, button("Сохранить роль", () => {
    if (role.value !== user.role && confirm(`Изменить роль пользователя ${user.username}?`)) {
      return manage(user, url, { method: "PATCH", body: { role: role.value } });
    }
  }), button(user.is_active ? "Заблокировать" : "Разблокировать", () => {
    if (confirm(`Изменить доступ для ${user.username}?`)) {
      return manage(user, url, { method: "PATCH", body: { is_active: !user.is_active } });
    }
  }), button("В архив", () => {
    if (confirm(`Архивировать учётную запись ${user.username}?`)) return manage(user, url + "/archive", { method: "POST" });
  }));
  article.append(controls);
  return article;
}

async function directory() {
  const number = ++requestNumber;
  $("#results").replaceChildren();
  $("#prev").disabled = $("#next").disabled = true;
  $("#count").textContent = "Загрузка…";
  const params = new URLSearchParams({ page, page_size: 20 });
  for (const [key, value] of new FormData(search)) {
    if (value && (key === "q" || view === "accounts")) params.set(key, value);
  }
  try {
    const path = view === "accounts" ? "/users" : "/users/readers";
    const result = await api(path + "?" + params);
    if (number !== requestNumber) return;
    $("#results").replaceChildren(...result.items.map(card));
    $("#count").textContent = result.total ? `Найдено: ${result.total}. Страница ${page} из ${Math.ceil(result.total / result.page_size)}.` : "Ничего не найдено.";
    $("#prev").disabled = page === 1;
    $("#next").disabled = page * result.page_size >= result.total;
  } catch (error) {
    if (number === requestNumber) { $("#count").textContent = ""; showMessage("Ошибка: " + error.message, true); }
  }
}
onSubmit("#search", async () => { page = 1; await directory(); });
$("#prev").onclick = () => { page--; directory(); };
$("#next").onclick = () => { page++; directory(); };

async function render() {
  requestNumber++;
  const user = getUser();
  view = location.hash.slice(1) || (user ? "profile" : "login");
  if (!["profile", "login", "register", "readers", "accounts", "monitoring"].includes(view)) view = "profile";
  if (!user && !["login", "register"].includes(view)) view = "login";
  if (user && ["login", "register"].includes(view)) view = "profile";
  if ((["accounts", "monitoring"].includes(view) && user?.role !== "admin") || (view === "readers" && user?.role === "reader")) view = "profile";
  const listing = ["readers", "accounts"].includes(view);
  for (const section of document.querySelectorAll("[data-view]")) section.hidden = section.dataset.view !== (listing ? "directory" : view);
  setMonitoringActive(view === "monitoring");
  if (view === "profile") {
    $("#my-role").textContent = roles[user.role];
    for (const input of $("#profile").querySelectorAll("input")) input.value = user[input.name] || "";
  }
  if (listing) {
    search.reset(); page = 1;
    $("#directory-title").textContent = view === "accounts" ? "Пользователи" : "Читатели";
    for (const label of document.querySelectorAll("[data-admin-filter]")) label.hidden = view !== "accounts";
    await directory();
  }
}
await startPage();
window.addEventListener("hashchange", render);
document.addEventListener("library:user", () => { if (!getUser()) render(); });
await render();
