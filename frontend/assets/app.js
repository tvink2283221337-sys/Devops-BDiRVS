/* Library Hub static frontend. API paths and payloads are based on the supplied OpenAPI schemas. */
(() => {
  "use strict";

  const TOKEN_KEY = "bdirvs.library.access_token";
  const USER_KEY = "bdirvs.library.user";
  const page = document.body.dataset.page || "home";
  const state = {
    token: sessionStorage.getItem(TOKEN_KEY) || "",
    user: null,
    bookPage: 1,
    bookQuery: "",
    bookPageSize: 12,
    bookTotal: 0
  };

  try { state.user = JSON.parse(sessionStorage.getItem(USER_KEY) || "null"); } catch { state.user = null; }

  const $ = (id) => document.getElementById(id);
  const node = (tag, cls = "", value = null) => {
    const result = document.createElement(tag);
    if (cls) result.className = cls;
    if (value !== null) result.textContent = String(value);
    return result;
  };
  const append = (parent, ...children) => {
    for (const child of children) if (child !== null && child !== undefined) parent.append(child);
    return parent;
  };
  const isStaff = () => !!state.user && ["admin", "librarian"].includes(state.user.role);
  const isReader = () => state.user?.role === "reader";
  const roleText = { reader: "Читатель", librarian: "Библиотекарь", admin: "Администратор" };
  const condText = { new: "Новое", good: "Хорошее", fair: "Удовлетворительное", damaged: "Повреждённое" };
  const statusText = {
    waiting: "В очереди", ready: "Готово к выдаче", fulfilled: "Выдано",
    cancelled: "Отменено", expired: "Истекло", available: "Доступен",
    reserved: "Забронирован", loaned: "Выдан", damaged: "Повреждён",
    written_off: "Списан", active: "Активна", overdue: "Просрочена", returned: "Возвращена"
  };
  const fmtDate = (input) => {
    if (!input) return "—";
    const date = new Date(input);
    return Number.isNaN(date.getTime()) ? "—" : new Intl.DateTimeFormat("ru-RU", { dateStyle: "medium", timeStyle: "short" }).format(date);
  };
  const positiveId = (input, label) => {
    const str = String(input ?? "").trim();
    if (!/^[1-9]\d*$/.test(str) || !Number.isSafeInteger(Number(str))) {
      throw new Error(`Поле «${label}» должно содержать положительный номер.`);
    }
    return Number(str);
  };
  const uuid = () => crypto.randomUUID();
  const errorDescription = (body, code) => {
    if (body && Array.isArray(body.detail)) {
      return body.detail.map((entry) => entry.msg || "Ошибка проверки").join("; ");
    }
    if (typeof body?.detail === "string") return body.detail;
    if (typeof body?.message === "string") return body.message;
    return `Ошибка API (HTTP ${code})`;
  };

  function toast(message, type = "info") {
    const region = $("toast-region");
    if (!region) return;
    const item = node("div", `toast ${type}`, message);
    item.setAttribute("role", type === "error" ? "alert" : "status");
    region.append(item);
    setTimeout(() => item.remove(), 6000);
  }

  function forgetAuth() {
    state.token = "";
    state.user = null;
    sessionStorage.removeItem(TOKEN_KEY);
    sessionStorage.removeItem(USER_KEY);
    renderHeader();
  }

  async function api(path, { method = "GET", body, authorization = false, idempotent = false } = {}) {
    const headers = { Accept: "application/json" };
    if (body !== undefined) headers["Content-Type"] = "application/json";
    if (authorization) {
      if (!state.token) throw new Error("Сначала войдите в библиотеку.");
      headers.Authorization = `Bearer ${state.token}`;
    }
    if (idempotent) headers["Idempotency-Key"] = uuid();
    const response = await fetch(path, {
      method,
      headers,
      body: body === undefined ? undefined : JSON.stringify(body),
      credentials: "same-origin",
      cache: "no-store"
    });
    const text = await response.text();
    let result = null;
    if (text) {
      try { result = JSON.parse(text); } catch { result = text; }
    }
    if (!response.ok) {
      if (response.status === 401 && authorization) forgetAuth();
      throw new Error(errorDescription(result, response.status));
    }
    return result;
  }

  function saveAuth(data) {
    if (!data?.access_token || !data?.user) throw new Error("Неверный ответ сервера авторизации.");
    state.token = data.access_token;
    state.user = data.user;
    sessionStorage.setItem(TOKEN_KEY, state.token);
    sessionStorage.setItem(USER_KEY, JSON.stringify(state.user));
    renderHeader();
  }

  function navLink(text, href, selected) {
    const link = node("a", selected ? "nav-link selected" : "nav-link", text);
    link.href = href;
    if (selected) link.setAttribute("aria-current", "page");
    return link;
  }

  function renderHeader() {
    const header = $("site-header");
    if (!header) return;
    header.replaceChildren();
    const wrap = node("div", "container header-inner");
    const brand = node("a", "brand");
    brand.href = "/";
    append(brand, node("span", "brand-mark", "L"), node("span", "brand-name", "LIBRARY HUB"));
    const nav = node("nav", "main-nav");
    nav.setAttribute("aria-label", "Основная навигация");
    append(nav,
      navLink("Главная", "/", page === "home"),
      navLink("Каталог", "/catalog/index.html", page === "catalog"),
      navLink("Выдача", "/lending/index.html", page === "lending")
    );
    const actions = node("div", "account-actions");
    if (state.token && state.user) {
      const profile = navLink(state.user.username, "/users/index.html", page === "users");
      profile.classList.add("profile-link");
      const leave = node("button", "btn mini ghost", "Выйти");
      leave.type = "button";
      leave.addEventListener("click", async () => {
        try { await api("/users/logout", { method: "POST", authorization: true }); } catch { /* Clear locally even if API logout fails. */ }
        forgetAuth();
        toast("Вы вышли из аккаунта.", "success");
        if (page === "users") updateUserPage();
        if (page === "lending") updateLendingPage();
        if (page === "catalog") refreshBooks();
      });
      append(actions, profile, leave);
    } else {
      const login = navLink("Войти", "/users/index.html", page === "users");
      login.classList.add("login-link");
      actions.append(login);
    }
    append(wrap, brand, nav, actions);
    header.append(wrap);
  }

  function renderFooter() {
    const footer = $("site-footer");
    if (!footer) return;
    const contents = node("div", "container footer-inner");
    append(contents, node("span", "footer-brand", "LIBRARY HUB"),
      node("span", "muted tiny", "Users · Catalog · Lending · RabbitMQ"));
    footer.append(contents);
  }

  async function verifySession() {
    if (!state.token) return;
    try {
      const user = await api("/users/me", { authorization: true });
      state.user = user;
      sessionStorage.setItem(USER_KEY, JSON.stringify(user));
    } catch {
      forgetAuth();
    }
    renderHeader();
  }

  function submitForm(id, handler) {
    const form = $(id);
    if (!form) return;
    form.addEventListener("submit", async (event) => {
      event.preventDefault();
      if (!form.reportValidity()) return;
      const submit = form.querySelector('button[type="submit"]');
      if (submit) submit.disabled = true;
      try {
        await handler(new FormData(form), form);
      } catch (error) {
        toast(error?.message || "Не удалось выполнить операцию.", "error");
      } finally {
        if (submit) submit.disabled = false;
      }
    });
  }

  function dataPair(label, value) {
    const wrap = node("div", "data-pair");
    append(wrap, node("dt", "muted tiny", label), node("dd", "", value ?? "—"));
    return wrap;
  }

  function updateUserPage() {
    if (page !== "users") return;
    $("auth-forms").hidden = !!state.user;
    $("profile-panel").hidden = !state.user;
    const details = $("profile-details");
    details.replaceChildren();
    if (!state.user) return;
    const dl = node("dl", "profile-grid");
    append(dl,
      dataPair("Логин", state.user.username),
      dataPair("Роль", roleText[state.user.role] || state.user.role),
      dataPair("ФИО", `${state.user.last_name} ${state.user.first_name}`),
      dataPair("Email", state.user.email),
      dataPair("ID читателя/пользователя", state.user.id)
    );
    details.append(dl);
  }

  function initUsers() {
    submitForm("login-form", async (values, form) => {
      const auth = await api("/users/login", {
        method: "POST",
        body: { username: values.get("username").trim(), password: values.get("password") }
      });
      saveAuth(auth);
      form.reset();
      updateUserPage();
      toast("Вы успешно вошли в библиотеку.", "success");
    });
    submitForm("register-form", async (values, form) => {
      await api("/users/register", {
        method: "POST",
        body: {
          username: values.get("username").trim(),
          email: values.get("email").trim(),
          password: values.get("password"),
          first_name: values.get("first_name").trim(),
          last_name: values.get("last_name").trim()
        }
      });
      form.reset();
      toast("Аккаунт создан. Теперь войдите с новым логином.", "success");
    });
    updateUserPage();
  }

  function bookCard(book) {
    const card = node("article", "book-card");
    const cover = node("div", "book-cover");
    append(cover, node("span", "cover-initial", (book.title || "К").slice(0, 1).toUpperCase()),
      node("span", "cover-decoration", "LIBRARY"));
    const content = node("div", "book-info");
    append(content, node("span", "book-id", `КНИГА #${book.id}`),
      node("h3", "", book.title),
      node("p", "book-authors", Array.isArray(book.authors) ? book.authors.join(", ") : "Автор не указан"));
    const chips = node("div", "chips");
    (book.genres || []).slice(0, 3).forEach((genre) => chips.append(node("span", "chip", genre)));
    content.append(chips);
    const available = Number(book.stock?.available ?? 0);
    const stock = node("div", "stock-row");
    const tag = node("span", `stock-tag ${available > 0 ? "available" : "unavailable"}`,
      available > 0 ? `Доступно: ${available}` : "Нет свободных экземпляров");
    const total = node("span", "muted tiny", `Всего: ${book.stock?.total ?? 0}`);
    append(stock, tag, total);
    const buttons = node("div", "book-buttons");
    const reserve = node("button", "btn small primary", available > 0 ? "Забронировать" : "Встать в очередь");
    reserve.type = "button";
    if (state.user && !isReader()) {
      reserve.disabled = true;
      reserve.title = "Бронирование доступно читателям";
    }
    reserve.addEventListener("click", async () => {
      if (!state.token) {
        toast("Сначала войдите как читатель.", "error");
        window.location.href = "/users/index.html";
        return;
      }
      if (!isReader()) return;
      reserve.disabled = true;
      try {
        const reservation = await api("/lending/reservations", {
          method: "POST", authorization: true, idempotent: true, body: { book_id: Number(book.id) }
        });
        toast(`Бронирование #${reservation.id} создано (${statusText[reservation.status] || reservation.status}).`, "success");
      } catch (error) { toast(error.message, "error"); }
      finally { reserve.disabled = false; }
    });
    buttons.append(reserve);
    if (isStaff()) {
      const addCopy = node("a", "btn small ghost", "Экземпляры →");
      addCopy.href = `/lending/index.html?book_id=${encodeURIComponent(book.id)}`;
      buttons.append(addCopy);
    }
    append(content, stock, buttons);
    if (book.stock?.as_of) append(content, node("span", "muted micro", `Остаток на ${fmtDate(book.stock.as_of)} · версия ${book.stock.version}`));
    append(card, cover, content);
    return card;
  }

  async function refreshBooks() {
    if (page !== "catalog") return;
    const list = $("books-list");
    list.replaceChildren(node("p", "muted", "Загрузка каталога…"));
    const params = new URLSearchParams({ page: String(state.bookPage), page_size: String(state.bookPageSize) });
    if (state.bookQuery) params.set("q", state.bookQuery);
    try {
      const result = await api(`/catalog/books?${params.toString()}`);
      state.bookTotal = result.total || 0;
      $("books-total").textContent = `(${state.bookTotal})`;
      $("books-page-label").textContent = `Страница ${state.bookPage}`;
      $("books-prev").disabled = state.bookPage <= 1;
      $("books-next").disabled = state.bookPage * state.bookPageSize >= state.bookTotal;
      $("catalog-page-status").textContent = state.bookTotal ? `Показано ${(result.items || []).length} из ${state.bookTotal}` : "Книг пока нет";
      list.replaceChildren();
      if (!(result.items || []).length) {
        list.append(node("div", "empty-state", "Книги не найдены. Попробуйте другой запрос."));
      } else {
        (result.items || []).forEach((book) => list.append(bookCard(book)));
      }
    } catch (error) {
      list.replaceChildren(node("p", "error-text", `Не удалось загрузить каталог: ${error.message}`));
    }
    $("catalog-staff").hidden = !isStaff();
  }

  function initCatalog() {
    submitForm("catalog-search", async (values) => {
      state.bookQuery = String(values.get("q") || "").trim();
      state.bookPage = 1;
      await refreshBooks();
    });
    $("catalog-refresh")?.addEventListener("click", refreshBooks);
    $("books-prev")?.addEventListener("click", async () => { state.bookPage -= 1; await refreshBooks(); });
    $("books-next")?.addEventListener("click", async () => { state.bookPage += 1; await refreshBooks(); });
    submitForm("book-create-form", async (values, form) => {
      const split = (key) => String(values.get(key)).split(",").map((part) => part.trim()).filter(Boolean);
      const data = {
        title: String(values.get("title")).trim(),
        authors: split("authors"), genres: split("genres"),
        publication_year: Number(values.get("publication_year")),
        language: String(values.get("language")).trim(),
        description: String(values.get("description") || "").trim() || null
      };
      if (!data.authors.length || !data.genres.length) throw new Error("Укажите хотя бы одного автора и один жанр.");
      const created = await api("/catalog/books", { method: "POST", authorization: true, body: data });
      toast(`Книга #${created.id} добавлена. Теперь создайте экземпляры на странице выдачи.`, "success");
      form.reset();
      state.bookQuery = ""; state.bookPage = 1; $("book-query").value = "";
      await refreshBooks();
    });
    refreshBooks();
  }

  function row(label, value) {
    const item = node("span", "meta-item");
    append(item, node("span", "muted tiny", label), node("strong", "", String(value ?? "—")));
    return item;
  }

  async function refreshReservations() {
    if (page !== "lending" || !state.user) return;
    const list = $("reservations-list");
    list.replaceChildren(node("p", "muted", "Загрузка бронирований…"));
    try {
      const endpoint = isStaff() ? "/lending/reservations?page_size=50" : "/lending/reservations/my?page_size=50";
      const result = await api(endpoint, { authorization: true });
      list.replaceChildren();
      if (!(result.items || []).length) {
        list.append(node("div", "empty-state", "Бронирований пока нет."));
        return;
      }
      for (const reservation of result.items) {
        const item = node("article", "info-row");
        const main = node("div", "info-row-main");
        append(main,
          node("div", "info-row-title", `Бронь #${reservation.id} · Книга #${reservation.book_id}`),
          node("span", `status-badge ${reservation.status}`, statusText[reservation.status] || reservation.status)
        );
        const meta = node("div", "meta-wrap");
        append(meta, row("Читатель", reservation.reader_id), row("Экземпляр", reservation.copy_id),
          row("Создано", fmtDate(reservation.created_at)), row("Позиция", reservation.queue_position));
        append(item, main, meta);
        if (["waiting", "ready"].includes(reservation.status) && (!isStaff() || reservation.reader_id === state.user.id)) {
          const cancel = node("button", "btn small ghost danger", "Отменить бронь");
          cancel.type = "button";
          cancel.addEventListener("click", async () => {
            if (!window.confirm(`Отменить бронь #${reservation.id}?`)) return;
            cancel.disabled = true;
            try {
              await api(`/lending/reservations/${reservation.id}/cancel`, {
                method: "POST", authorization: true, idempotent: true, body: null
              });
              toast("Бронь отменена.", "success");
              await refreshReservations();
            } catch (error) { toast(error.message, "error"); cancel.disabled = false; }
          });
          item.append(cancel);
        }
        list.append(item);
      }
    } catch (error) { list.replaceChildren(node("p", "error-text", error.message)); }
  }

  async function refreshLoans() {
    if (page !== "lending" || !state.user) return;
    const list = $("loans-list");
    list.replaceChildren(node("p", "muted", "Загрузка выдач…"));
    try {
      const endpoint = isStaff() ? "/lending/loans?page_size=50" : "/lending/loans/my?page_size=50";
      const result = await api(endpoint, { authorization: true });
      list.replaceChildren();
      if (!(result.items || []).length) { list.append(node("div", "empty-state", "Выдач пока нет.")); return; }
      for (const loan of result.items) {
        const item = node("article", "info-row");
        const main = node("div", "info-row-main");
        append(main, node("div", "info-row-title", `Выдача #${loan.id} · Книга #${loan.book_id}`),
          node("span", `status-badge ${loan.status}`, statusText[loan.status] || loan.status));
        const meta = node("div", "meta-wrap");
        append(meta, row("Читатель", loan.reader_id), row("Экземпляр", loan.copy_id),
          row("Выдано", fmtDate(loan.issued_at)), row("Вернуть до", fmtDate(loan.due_at)));
        append(item, main, meta);
        if (isStaff() && loan.status !== "returned") {
          const btn = node("button", "btn small ghost", "Оформить возврат #" + loan.id);
          btn.type = "button";
          btn.addEventListener("click", () => {
            const input = document.querySelector('#loan-return-form [name="loan_id"]');
            input.value = loan.id;
            input.focus();
            input.scrollIntoView({ behavior: "smooth", block: "center" });
          });
          item.append(btn);
        }
        list.append(item);
      }
    } catch (error) { list.replaceChildren(node("p", "error-text", error.message)); }
  }

  async function refreshCopies() {
    if (page !== "lending" || !isStaff()) return;
    const list = $("copies-list");
    list.replaceChildren(node("p", "muted", "Загрузка экземпляров…"));
    try {
      const result = await api("/lending/copies?page_size=50", { authorization: true });
      list.replaceChildren();
      if (!(result.items || []).length) { list.append(node("div", "empty-state", "Экземпляров пока нет.")); return; }
      for (const copy of result.items) {
        const item = node("article", "info-row compact");
        const title = node("div", "info-row-main");
        append(title, node("div", "info-row-title", `${copy.inventory_code} · Книга #${copy.book_id}`),
          node("span", `status-badge ${copy.status}`, statusText[copy.status] || copy.status));
        const meta = node("div", "meta-wrap");
        append(meta, row("ID экземпляра", copy.id), row("Состояние", condText[copy.condition] || copy.condition));
        append(item, title, meta);
        list.append(item);
      }
    } catch (error) { list.replaceChildren(node("p", "error-text", error.message)); }
  }

  async function refreshLending() {
    await Promise.all([refreshReservations(), refreshLoans(), refreshCopies()]);
  }

  function updateLendingPage() {
    if (page !== "lending") return;
    $("lending-login-required").hidden = !!state.user;
    $("lending-content").hidden = !state.user;
    if (!state.user) return;
    $("reserve-section").hidden = !isReader();
    $("lending-staff").hidden = !isStaff();
    $("reservation-heading").textContent = isStaff() ? "Все бронирования" : "Мои бронирования";
    $("loan-heading").textContent = isStaff() ? "Все выдачи" : "Мои выдачи";
    refreshLending();
  }

  function initLending() {
    const qs = new URLSearchParams(window.location.search);
    if (/^[1-9]\d*$/.test(qs.get("book_id") || "")) {
      const input = document.querySelector('#copies-create-form [name="book_id"]');
      if (input) input.value = qs.get("book_id");
    }
    $("reservations-refresh")?.addEventListener("click", refreshReservations);
    $("loans-refresh")?.addEventListener("click", refreshLoans);
    $("copies-refresh")?.addEventListener("click", refreshCopies);
    submitForm("reservation-create-form", async (values, form) => {
      const bookId = positiveId(values.get("book_id"), "ID книги");
      const result = await api("/lending/reservations", {
        method: "POST", authorization: true, idempotent: true, body: { book_id: bookId }
      });
      toast(`Бронирование #${result.id} создано. Статус: ${statusText[result.status] || result.status}`, "success");
      form.reset();
      await refreshReservations();
    });
    submitForm("copies-create-form", async (values, form) => {
      const bookId = positiveId(values.get("book_id"), "ID книги");
      const count = positiveId(values.get("quantity"), "Количество");
      if (count > 1000) throw new Error("За один раз можно добавить не более 1000 экземпляров.");
      const result = await api("/lending/copies", {
        method: "POST", authorization: true, idempotent: true,
        body: { book_id: bookId, quantity: count, condition: String(values.get("condition")) }
      });
      toast(`Добавлено экземпляров: ${(result.items || []).length}. Остаток обновится через RabbitMQ.`, "success");
      form.reset();
      await refreshCopies();
    });
    submitForm("loan-create-form", async (values, form) => {
      const body = {
        reader_id: positiveId(values.get("reader_id"), "ID читателя"),
        copy_id: positiveId(values.get("copy_id"), "ID экземпляра")
      };
      if (String(values.get("reservation_id") || "").trim()) {
        body.reservation_id = positiveId(values.get("reservation_id"), "ID брони");
      }
      const result = await api("/lending/loans", { method: "POST", authorization: true, idempotent: true, body });
      toast(`Выдача #${result.id} оформлена.`, "success");
      form.reset();
      await refreshLending();
    });
    submitForm("loan-return-form", async (values, form) => {
      const id = positiveId(values.get("loan_id"), "ID выдачи");
      const condition = String(values.get("condition"));
      const note = String(values.get("note") || "").trim() || null;
      const result = await api(`/lending/loans/${id}/return`, {
        method: "POST", authorization: true, idempotent: true, body: { condition, note }
      });
      toast(`Выдача #${result.id} закрыта. Остаток обновится через RabbitMQ.`, "success");
      form.reset();
      await refreshLending();
    });
    updateLendingPage();
  }

  async function main() {
    renderHeader();
    renderFooter();
    await verifySession();
    if (page === "users") initUsers();
    if (page === "catalog") initCatalog();
    if (page === "lending") initLending();
  }

  main().catch((error) => toast(`Ошибка интерфейса: ${error.message}`, "error"));
})();
