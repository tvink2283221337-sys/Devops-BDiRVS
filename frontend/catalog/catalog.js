import { loginLink } from "../assets/common.js?v=appearance-2";

function element(tag, content) {
  const node = document.createElement(tag);
  if (content !== undefined) node.textContent = content;
  return node;
}

function message(error) {
  return error?.error?.message ?? error?.message ?? "Не удалось выполнить запрос.";
}

function setWarning(root, degraded) {
  const warning = root.querySelector("[data-warning]");
  warning.hidden = !degraded;
  warning.textContent = degraded ? "Каталог показывает сохранённые данные. Наличие могло измениться." : "";
}

async function publicRead(fetchPublic, path) {
  let response;
  let body;
  try {
    response = await fetchPublic(path, { credentials: "omit", cache: "no-store" });
    body = await response.json();
  } catch {
    throw new Error("Каталог недоступен. Повторите запрос позже.");
  }
  if (!response.ok) throw new Error(body?.error?.message ?? "Каталог недоступен.");
  return { body, degraded: response.headers.get("X-Catalog-Degraded") };
}

const demoCovers = [
  [/^Хоббит$/u, "Джон Рональд Руэл Толкин", "hobbit-demo"],
  [/^Вокруг света за 80 дней$/u, "Жюль Верн", "world-demo"],
  [/^Робинзон Крузо$/u, "Даниэль Дефо", "crusoe-demo"],
  [/^Гордость и предубеждение$/u, "Джейн Остин", "austen-demo"],
  [/^Машина времени$/u, "Герберт Уэллс", "time-machine-demo"],
  [/^Путь Абая(?: · [0-9a-f]{8})?$/u, "Мухтар Ауэзов", "abai-demo"],
  [/^Белый пароход$/u, "Чингиз Айтматов", "white-ship-demo"],
  [/^Маленький принц$/u, "Антуан де Сент-Экзюпери", "little-prince-demo"],
  [/^Двадцать тысяч лье под водой$/u, "Жюль Верн", "underwater-demo"],
  [/^Собака Баскервилей$/u, "Артур Конан Дойл", "baskerville-demo"],
  [/^Остров сокровищ$/u, "Роберт Льюис Стивенсон", "treasure-demo"],
  [/^Алиса в Стране чудес$/u, "Льюис Кэрролл", "alice-demo"],
];

function cover(book) {
  const container = element("div");
  container.className = "catalog-cover";
  const placeholder = element("span", "Нет обложки");
  container.append(placeholder);
  const edition = demoCovers.find(([title, author]) => title.test(book.title) && book.authors.includes(author));
  const demo = edition ? "/assets/covers/" + edition[2] + ".svg" : null;
  const supplied = book.cover_url && URL.canParse(book.cover_url) ? new URL(book.cover_url) : null;
  const coverUrl = supplied && ["http:", "https:"].includes(supplied.protocol) ? supplied.href : null;
  if (!coverUrl && !demo) return container;

  const image = element("img");
  const useDemo = () => {
    image.alt = `Демонстрационная обложка книги «${book.title}»`;
    image.src = demo;
  };
  image.loading = "lazy";
  image.addEventListener("error", () => {
    if (demo && image.getAttribute("src") !== demo) {
      useDemo();
      return;
    }
    image.remove();
    placeholder.hidden = false;
  });
  image.addEventListener("load", () => { placeholder.hidden = true; }, { once: true });
  if (coverUrl) {
    image.alt = `Обложка книги «${book.title}»`;
    image.src = coverUrl;
  } else {
    useDemo();
  }
  container.append(image);
  return container;
}

function credits(book) {
  const parts = [element("p", book.authors.join(", "))];
  if (book.genres.length) parts.push(element("p", book.genres.join(", ")));
  return parts;
}

function stockInfo(stock) {
  const availability = element("p", `В наличии: ${stock.available} из ${stock.total}`);
  availability.className = "availability";
  availability.dataset.available = stock.available > 0;
  const label = element("p", "Снимок наличия: ");
  label.className = "catalog-stock-time";
  const stamp = element("time", new Intl.DateTimeFormat("ru-RU", {
    dateStyle: "medium", timeStyle: "short",
  }).format(new Date(stock.as_of)));
  stamp.dateTime = stock.as_of;
  label.append(stamp);
  return [availability, label];
}

function card(book) {
  const node = element("article");
  node.className = "card catalog-card";
  const title = element("h2");
  const link = element("a", book.title);
  link.href = `/catalog/book/${encodeURIComponent(book.id)}`;
  title.append(link);
  node.append(cover(book), title, ...credits(book), ...stockInfo(book.stock));
  return node;
}

function paginator(root, load) {
  const controls = root.querySelector("[data-pagination]");
  const previous = controls.querySelector("[data-previous]");
  const next = controls.querySelector("[data-next]");
  let page = 1;
  previous.addEventListener("click", () => void load(page - 1));
  next.addEventListener("click", () => void load(page + 1));
  return (list) => {
    page = list?.page ?? 1;
    const pages = Math.max(1, Math.ceil((list?.total ?? 0) / (list?.page_size ?? 20)));
    controls.hidden = !list || pages <= 1;
    previous.disabled = page <= 1;
    next.disabled = page >= pages;
    controls.querySelector("[data-page-label]").textContent = `Страница ${page} из ${pages}`;
  };
}

function paramsFor(form, page) {
  const params = new URLSearchParams({ page });
  for (const [name, value] of new FormData(form)) {
    if (value.trim()) params.set(name, value.trim());
  }
  return params;
}

async function showList(root, fetchPublic) {
  const form = root.querySelector("[data-search]");
  const slot = root.querySelector("[data-books]");
  const status = root.querySelector("[data-status]");
  let requestNumber = 0;
  const updatePage = paginator(root, load);
  const fields = form.elements;
  const quick = Array.from(form.querySelectorAll("[data-quick]"));
  const initial = new URLSearchParams(location.search);
  const initialGenre = initial.get("genre")?.trim();
  if (initialGenre) fields.genre.add(new Option(initialGenre, initialGenre));
  for (const name of ["q", "author", "isbn", "genre", "year", "language", "available", "sort"]) {
    if (initial.has(name)) fields[name].value = name === "genre" ? initialGenre ?? "" : initial.get(name);
  }
  fields.sort.value ||= "title";
  if (["author", "isbn", "year", "language"].some(name => fields[name].value) || fields.available.value === "false") {
    form.querySelector("details").open = true;
  }

  function updateChips() {
    for (const button of quick) {
      const active = button.dataset.quick === "all" ? !fields.available.value && !fields.genre.value
        : fields.available.value === "true";
      button.setAttribute("aria-pressed", String(active));
    }
  }

  async function load(page = 1) {
    if (!form.reportValidity()) return;
    const current = ++requestNumber;
    const params = paramsFor(form, page);
    const urlParams = new URLSearchParams(params);
    if (page === 1) urlParams.delete("page");
    if (urlParams.get("sort") === "title") urlParams.delete("sort");
    const query = urlParams.toString();
    const href = location.pathname + (query ? "?" + query : "") + location.hash;
    if (href !== location.pathname + location.search + location.hash) history.replaceState(null, "", href);
    updateChips();
    status.textContent = "Загрузка книг…";
    try {
      const { body, degraded } = await publicRead(fetchPublic, "/catalog/books?" + params);
      if (current !== requestNumber) return;
      setWarning(root, degraded);
      slot.replaceChildren(...body.items.map(card));
      status.textContent = body.total ? `Найдено: ${body.total}` : "Ничего не найдено.";
      updatePage(body);
    } catch (error) {
      if (current !== requestNumber) return;
      slot.replaceChildren();
      setWarning(root, null);
      status.textContent = "Ошибка: " + message(error);
      updatePage(null);
    }
  }

  form.addEventListener("submit", (event) => { event.preventDefault(); void load(); });
  form.addEventListener("reset", () => setTimeout(() => void load(), 0));
  fields.year.max = new Date().getUTCFullYear();
  fields.sort.addEventListener("change", () => void load());
  for (const button of quick) {
    button.addEventListener("click", () => {
      if (button.dataset.quick === "all") {
        fields.genre.value = "";
        fields.available.value = "";
      } else {
        fields.available.value = fields.available.value === "true" ? "" : "true";
      }
      void load();
    });
  }
  fields.genre.addEventListener("change", () => void load());
  fields.available.addEventListener("change", updateChips);

  async function loadGenres() {
    const names = new Set();
    let page = 1;
    while (true) {
      const { body } = await publicRead(fetchPublic, "/catalog/genres?page=" + page + "&page_size=100");
      if (!body.items.length) break;
      for (const { name } of body.items) names.add(name);
      if (page * body.page_size >= body.total) break;
      page += 1;
    }
    const selected = fields.genre.value;
    const options = [...names].sort(new Intl.Collator("ru").compare);
    if (selected && !names.has(selected)) options.unshift(selected);
    fields.genre.replaceChildren(new Option("Все жанры", "", true), ...options.map(name => new Option(name, name)));
    fields.genre.value = selected;
  }

  void loadGenres().catch(() => {
    const state = root.querySelector("#catalog-genre-state");
    state.textContent = "Не удалось загрузить список жанров. Обновите страницу.";
    state.hidden = false;
  });
  const initialPage = Number(initial.get("page"));
  await load(Number.isSafeInteger(initialPage) && initialPage > 0 ? initialPage : 1);
}

function addReservation(slot, book, api) {
  const button = element("button", "Забронировать");
  button.type = "button";
  const status = element("p");
  status.className = "notice";
  status.hidden = true;
  status.setAttribute("role", "status");
  let key;
  button.addEventListener("click", async () => {
    if (button.disabled) return;
    button.disabled = true;
    status.hidden = true;
    status.classList.remove("error");
    status.textContent = "";
    try {
      key ??= crypto.randomUUID();
      const result = await api("/lending/reservations", {
        method: "POST", body: { book_id: book.id }, idempotencyKey: key,
      });
      status.textContent = result.status === "waiting"
        ? `Бронь в очереди. Позиция: ${result.queue_position}.`
        : "Бронь готова.";
    } catch (error) {
      status.textContent = "Ошибка: " + message(error);
      status.classList.add("error");
      button.disabled = false;
    } finally {
      status.hidden = false;
    }
  });
  slot.append(button, status);
}

async function showBook(root, fetchPublic, api, user) {
  const status = root.querySelector("[data-status]");
  const id = location.pathname.match(/^\/catalog\/book\/([1-9]\d*)$/)?.[1]
    ?? new URLSearchParams(location.search).get("id") ?? "";
  if (!/^[1-9][0-9]*$/.test(id)) {
    status.textContent = "Книга не найдена.";
    return;
  }
  status.textContent = "Загрузка книги…";
  try {
    const { body: book, degraded } = await publicRead(fetchPublic, `/catalog/books/${id}`);
    const body = element("div");
    const details = element("dl");
    for (const [label, value] of [
      ["Год издания", book.publication_year], ["Язык", book.language],
      ["Издательство", book.publisher], ["ISBN", book.isbn],
    ]) {
      if (value !== null && value !== undefined) details.append(element("dt", label), element("dd", value));
    }
    body.append(element("h1", book.title), ...credits(book), ...stockInfo(book.stock));
    const actions = element("div");
    actions.className = "catalog-book-actions";
    if (user?.role === "reader") addReservation(actions, book, api);
    else {
      const action = element("a", user ? "Добавить экземпляры" : "Войти для бронирования");
      action.className = "primary";
      action.href = user ? "/lending?add_book_id=" + encodeURIComponent(id) + "#copies" : loginLink("/catalog/book/" + id);
      actions.append(action);
    }
    body.append(actions, details);
    if (book.description) {
      const description = element("p", book.description);
      description.className = "catalog-description";
      body.append(description);
    }
    root.querySelector("[data-book]").append(cover(book), body);
    setWarning(root, degraded);
    status.textContent = "";
  } catch (error) {
    status.textContent = "Ошибка: " + message(error);
  }
}

function editorData(form) {
  const data = new FormData(form);
  const input = (name) => data.get(name).trim();
  const names = (name) => input(name).split(/\r?\n/).map((name) => name.trim()).filter(Boolean);
  return {
    title: input("title"), authors: names("authors"), genres: names("genres"),
    publication_year: Number(input("publication_year")), language: input("language"),
    isbn: input("isbn") || null, description: input("description") || null,
    publisher: input("publisher") || null, cover_url: input("cover_url") || null,
  };
}

async function showStaff(root, api, user) {
  const status = root.querySelector("[data-status]");
  if (!["librarian", "admin"].includes(user?.role)) {
    status.textContent = "Для управления каталогом войдите как сотрудник.";
    return;
  }
  root.querySelector("[data-staff-content]").hidden = false;
  const notice = root.querySelector("#catalog-notice");
  const form = root.querySelector("[data-search]");
  const editor = root.querySelector("[data-editor]");
  const editorStatus = editor.querySelector("[data-editor-status]");
  const results = root.querySelector("[data-books]");
  const updatePage = paginator(root, load);
  let selectedBook = null;
  let requestNumber = 0;

  function openEditor(book = null) {
    editor.reset();
    editor.elements.publication_year.max = new Date().getUTCFullYear();
    selectedBook = book;
    if (book) {
      for (const field of Object.keys(editorData(editor))) {
        const value = book[field];
        editor.elements[field].value = Array.isArray(value) ? value.join("\n") : value ?? "";
      }
    }
    editor.querySelector("[data-editor-title]").textContent = book ? "Редактирование книги" : "Новая книга";
    editorStatus.textContent = "";
    editor.hidden = false;
    editor.elements.title.focus();
  }

  function staffItem(book) {
    const node = element("article");
    node.className = "card catalog-staff-item";
    const information = element("div");
    information.append(element("h2", book.title), element("span", book.authors.join(", ")));
    const actions = element("div");
    actions.className = "catalog-actions";
    const edit = element("button", "Редактировать");
    edit.type = "button";
    edit.addEventListener("click", () => openEditor(book));
    actions.append(edit);
    if (book.archived_at) {
      actions.append(element("span", "В архиве"));
    } else {
      const archive = element("button", "Архивировать");
      archive.type = "button";
      archive.addEventListener("click", async () => {
        if (!confirm(`Архивировать «${book.title}»?`)) return;
        archive.disabled = true;
        try {
          await api(`/catalog/books/${book.id}/archive`, { method: "POST" });
          if (selectedBook?.id === book.id) editor.hidden = true;
          await load();
        } catch (error) {
          status.textContent = "Ошибка: " + message(error);
          archive.disabled = false;
        }
      });
      archive.className = "secondary";
      const details = element("a", "Открыть карточку");
      details.href = "/catalog/book/" + encodeURIComponent(book.id);
      actions.append(details, archive);
    }
    node.append(information, actions);
    return node;
  }

  async function load(page = 1) {
    const current = ++requestNumber;
    status.textContent = "Загрузка книг…";
    try {
      const list = await api(`/catalog/staff/books?${paramsFor(form, page)}`);
      if (current !== requestNumber) return;
      results.replaceChildren(...list.items.map(staffItem));
      status.textContent = list.total ? `Найдено: ${list.total}` : "Ничего не найдено.";
      updatePage(list);
    } catch (error) {
      if (current !== requestNumber) return;
      results.replaceChildren();
      status.textContent = "Ошибка: " + message(error);
      updatePage(null);
    }
  }

  root.querySelector("[data-new-book]").addEventListener("click", () => openEditor());
  root.querySelector("[data-close-editor]").addEventListener("click", () => { editor.hidden = true; });
  form.addEventListener("submit", (event) => { event.preventDefault(); void load(); });
  editor.addEventListener("submit", async (event) => {
    event.preventDefault();
    const submit = editor.querySelector('button[type="submit"]');
    if (submit.disabled) return;
    submit.disabled = true;
    editorStatus.textContent = "";
    notice.hidden = true;
    const data = editorData(editor);
    const book = selectedBook;
    try {
      if (book) {
        const patch = Object.fromEntries(Object.entries(data).filter(
          ([field, value]) => JSON.stringify(value) !== JSON.stringify(book[field]),
        ));
        if (Object.keys(patch).length) await api(`/catalog/books/${book.id}`, { method: "PATCH", body: patch });
      } else {
        await api("/catalog/books", { method: "POST", body: data });
      }
      editor.hidden = true;
      notice.textContent = "Сохранено: " + data.title;
      notice.hidden = false;
      await load();
    } catch (error) {
      editorStatus.textContent = message(error);
    } finally {
      submit.disabled = false;
    }
  });
  await load();
}

export async function startCatalog({ api, getUser, fetchPublic = fetch }) {
  const root = document.querySelector("[data-catalog-page]");
  const page = root.dataset.catalogPage;
  const userPromise = Promise.resolve().then(getUser).catch(() => null);
  if (page === "list") return showList(root, fetchPublic);
  const user = await userPromise;
  if (page === "book") await showBook(root, fetchPublic, api, user);
  if (page === "staff") await showStaff(root, api, user);
}
