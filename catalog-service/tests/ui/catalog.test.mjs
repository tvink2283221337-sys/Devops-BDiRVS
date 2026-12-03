import assert from "node:assert/strict";
import { readFile } from "node:fs/promises";
import test from "node:test";
import { JSDOM } from "jsdom";
import { startCatalog } from "/frontend/catalog/catalog.js";

const book = {
  id: 42, title: "Распределённые системы",
  authors: ["Анна Автор", "Иван Соавтор"], genres: ["Наука", "Технологии"],
  publication_year: 2022, language: "Русский", isbn: null, description: "Описание",
  publisher: null, cover_url: null, archived_at: null,
  stock: { total: 3, available: 0, version: 7, as_of: "2026-03-01T09:00:00Z" },
};

function json(data, headers = {}) {
  return new Response(JSON.stringify(data), { headers: { "Content-Type": "application/json", ...headers } });
}

async function usePage(t, page) {
  const html = await readFile(`/frontend/catalog/${page.split("?")[0]}`, "utf8");
  const dom = new JSDOM(html, { url: `https://library.test/catalog/${page}` });
  t.after(() => dom.window.close());
  Object.assign(globalThis, {
    document: dom.window.document,
    location: dom.window.location,
    FormData: dom.window.FormData,
    confirm: () => true,
  });
  return dom.window;
}

const tick = () => new Promise((resolve) => setImmediate(resolve));

test("public search renders cards, stock timestamp, and degradation without auth", async (t) => {
  const win = await usePage(t, "index.html");
  const calls = [];
  await startCatalog({
    getUser: () => null,
    api: () => assert.fail("Public requests should work without the shared auth client"),
    fetchPublic: async (url, options) => {
      calls.push(url);
      assert.equal(options.credentials, "omit");
      if (url.startsWith("/catalog/genres")) return json({ items: [{ id: 1, name: "Наука" }] });
      return json({ items: [book], total: 21, page: 1, page_size: 20 }, { "X-Catalog-Degraded": "standby" });
    },
  });

  assert.match(document.querySelector("[data-books]").textContent, /Распределённые системы.*В наличии: 0 из 3/s);
  assert.equal(document.querySelector("time").dateTime, book.stock.as_of);
  assert.equal(document.querySelector("[data-warning]").hidden, false);
  assert.equal(document.querySelector("[data-staff-link]").hidden, true);
  assert.match(document.querySelector("h2 a").href, /book\.html\?id=42$/);
  assert.match(document.querySelector(".catalog-cover").textContent, /Нет обложки/);
  document.querySelector("[data-next]").click();
  await tick();
  assert.match(calls.at(-1), /page=2/);
  const form = document.querySelector("[data-search]");
  form.elements.genre.value = "Наука";
  form.elements.available.value = "false";
  form.dispatchEvent(new win.Event("submit", { bubbles: true, cancelable: true }));
  await tick();
  const filters = new URL(calls.at(-1), "https://library.test").searchParams;
  assert.equal(filters.get("genre"), "Наука");
  assert.equal(filters.get("available"), "false");
  assert.equal(filters.get("page"), "1");
});

test("reader may queue a reservation with zero available copies and reuses the UUID", async (t) => {
  const win = await usePage(t, "book.html?id=42");
  const calls = [];
  await startCatalog({
    getUser: async () => ({ role: "reader" }),
    fetchPublic: async (url) => {
      assert.equal(url, "/catalog/books/42");
      return json({ ...book, cover_url: "https://example.org/invalid-image.jpg" });
    },
    api: async (path, options) => {
      calls.push({ path, ...options });
      if (calls.length === 1) throw new Error("Временная ошибка");
      return { status: "waiting", queue_position: 2 };
    },
  });
  const image = document.querySelector("img");
  image.dispatchEvent(new win.Event("error"));
  assert.equal(document.querySelector("img"), null);
  assert.match(document.querySelector(".catalog-cover").textContent, /Нет обложки/);
  const button = document.querySelector("[data-book] button");
  button.click();
  await tick();
  assert.equal(button.disabled, false);
  assert.match(document.querySelector("[data-book]").textContent, /Временная ошибка/);
  button.click();
  await tick();
  assert.equal(button.disabled, true);
  assert.equal(calls[1].path, "/lending/reservations");
  assert.equal(calls[1].method, "POST");
  assert.deepEqual(calls[1].body, { book_id: 42 });
  assert.match(calls[1].idempotencyKey, /^[0-9a-f]{8}-[0-9a-f-]{27}$/i);
  assert.equal(calls[0].idempotencyKey, calls[1].idempotencyKey);
  assert.match(document.querySelector("[data-book]").textContent, /Позиция: 2/);
});

test("staff uses shared client to create, partially edit and archive", async (t) => {
  const win = await usePage(t, "staff.html");
  const calls = [];
  await startCatalog({
    getUser: () => ({ role: "librarian" }),
    api: async (path, options = {}) => {
      calls.push({ path, ...options });
      return { items: [book], total: 1, page: 1, page_size: 20 };
    },
  });
  const editor = document.querySelector("[data-editor]");
  const submit = () => editor.dispatchEvent(new win.Event("submit", { bubbles: true, cancelable: true }));
  document.querySelector("[data-new-book]").click();
  editor.elements.title.value = "Новое издание";
  editor.elements.authors.value = "Анна Автор\nИван Соавтор";
  editor.elements.publication_year.value = "2025";
  editor.elements.language.value = "Русский";
  submit();
  await tick();
  assert.equal(calls[1].path, "/catalog/books");
  assert.equal(calls[1].method, "POST");
  assert.deepEqual(calls[1].body.authors, book.authors);
  assert.equal(calls[1].body.isbn, null);

  document.querySelector(".catalog-staff-item button").click();
  editor.elements.description.value = "Новый текст";
  submit();
  await tick();
  assert.deepEqual(calls.find(({ method }) => method === "PATCH"), {
    path: "/catalog/books/42", method: "PATCH", body: { description: "Новый текст" },
  });

  document.querySelectorAll(".catalog-staff-item button")[1].click();
  await tick();
  assert.ok(calls.some(({ path, method }) => path === "/catalog/books/42/archive" && method === "POST"));
});

test("guest cannot load staff data", async (t) => {
  await usePage(t, "staff.html");
  await startCatalog({ getUser: () => null, api: () => assert.fail("Staff API call for guest") });
  assert.equal(document.querySelector("[data-staff-content]").hidden, true);
  assert.match(document.querySelector("[data-status]").textContent, /войдите как сотрудник/);
});

test("public page reads the live Catalog API in Docker", async (t) => {
  await usePage(t, "index.html");
  await startCatalog({
    getUser: () => null,
    api: () => assert.fail("The public catalog should not use staff auth"),
    fetchPublic: (path, options) => fetch(new URL(path, "http://catalog:8000"), options),
  });
  assert.match(document.querySelector("[data-status]").textContent, /^(Найдено: [1-9][0-9]*|Книги не найдены\.)$/);
  for (const card of document.querySelectorAll(".catalog-card")) {
    assert.ok(card.querySelector("a").href.includes("book.html?id="));
    assert.ok(card.querySelector("time").dateTime);
  }
});
