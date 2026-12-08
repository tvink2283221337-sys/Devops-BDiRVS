import assert from "node:assert/strict";
import { createHash, randomUUID, X509Certificate } from "node:crypto";
import { mkdir, readFile } from "node:fs/promises";
import { createRequire } from "node:module";
import { resolve } from "node:path";

const require = createRequire(import.meta.url);
const { chromium } = require(process.env.PLAYWRIGHT_MODULE || "playwright");
const base = process.env.BROWSER_GATEWAY ?? "https://localhost:8080";
const dir = process.env.SCREENSHOT_DIR;
const config = Object.fromEntries((await readFile(".env", "utf8")).trim().split(/\r?\n/).map(line => {
  const split = line.indexOf("=");
  return [line.slice(0, split), line.slice(split + 1)];
}));
const cert = new X509Certificate(await readFile("nginx/certs/server.crt"));
const spki = createHash("sha256").update(cert.publicKey.export({ type: "spki", format: "der" })).digest("base64");
const title = "Путь Абая";
const suffix = randomUUID().slice(0, 8);
const demoTitle = process.env.DEMO_TITLE ?? (title + " · " + suffix);
const reader = { username: "reader_" + suffix, password: "Demo-" + randomUUID(), first_name: "Демо", last_name: "Читатель" };
const browser = await chromium.launch({
  executablePath: process.env.BROWSER_EXECUTABLE,
  // Match a human-paced demo; do not change the gateway rate limiter.
  slowMo: 180,
  args: ["--ignore-certificate-errors-spki-list=" + spki],
});
const failures = [];
const checkResponse = (page, path, method, status, action, readBody = true) => Promise.all([
  page.waitForResponse(r => new URL(r.url()).pathname === path && r.request().method() === method),
  action(),
]).then(([r]) => {
  assert.equal(r.status(), status, method + " " + path);
  return readBody && status !== 204 ? r.json() : null;
});
const wait = (page, text) => page.getByText(text, { exact: true }).first().waitFor();
async function newPage(viewport = { width: 1440, height: 1000 }) {
  const page = await (await browser.newContext({ viewport })).newPage();
  page.on("pageerror", error => failures.push(error.message));
  page.on("requestfailed", req => {
    if (["script", "stylesheet"].includes(req.resourceType())) failures.push(req.url());
  });
  page.on("response", res => {
    if (["script", "stylesheet"].includes(res.request().resourceType()) && !res.ok()) failures.push(res.url());
  });
  return page;
}
async function visit(page, path) {
  const response = await page.goto(base + path) ?? await page.reload();
  assert.equal(response.status(), 200, path);
  await page.locator("header .brand").waitFor();
  await page.locator("footer a[href='/catalog']").waitFor();
  const current = page.locator("header [aria-current='page']");
  await current.first().waitFor();
  assert.equal(await current.count(), 1, path);
}
async function login(page, account) {
  const form = page.locator("#login");
  await form.locator("[name=username]").fill(account.username);
  await form.locator("[name=password]").fill(account.password);
  return checkResponse(page, "/users/login", "POST", 200, () => form.locator("button").click(), false);
}
async function stock(page, book, available) {
  const expected = "В наличии: " + available + " из 1";
  for (let i = 0; i < 18; i++) {
    await visit(page, "/catalog/book/" + book);
    await page.locator("[data-book] h1").waitFor({ timeout: 2500 }).catch(() => {});
    if (await page.getByText(expected, { exact: true }).count()) return;
    await page.waitForTimeout(1250);
  }
  throw new Error("Catalog stock did not reach " + expected);
}
try {
  const staff = await newPage();
  await visit(staff, "/account");
  await login(staff, { username: config.ADMIN_USERNAME, password: config.ADMIN_PASSWORD });
  await wait(staff, "Мой профиль");
  await visit(staff, "/");
  await staff.locator("#feature-lending").getByText("Открыть выдачи →").waitFor();
  assert.equal(await staff.locator("#feature-lending").getAttribute("href"), "/lending");
  await visit(staff, "/catalog/staff");
  await staff.locator("[data-new-book]").click();
  const editor = staff.locator("[data-editor]");
  for (const [key, value] of Object.entries({
    title: demoTitle, authors: "Мухтар Ауэзов", genres: "Роман", publication_year: "1942",
    language: "Русский", description: "Роман-эпопея о казахском поэте Абае Кунанбаеве.",
  })) await editor.locator("[name=" + key + "]").fill(value);
  const book = await checkResponse(staff, "/catalog/books", "POST", 201, () => editor.locator("button[type=submit]").click());
  await staff.locator("[data-search] [name=q]").fill(demoTitle);
  await staff.locator("[data-search] button[type=submit]").click();
  await staff.locator(".catalog-staff-item").filter({ hasText: demoTitle }).getByRole("link", { name: "Открыть карточку" }).click();
  await staff.getByRole("link", { name: "Добавить экземпляры" }).click();
  assert.equal(await staff.locator("#action-book_id").inputValue(), String(book.id));
  await checkResponse(staff, "/lending/copies", "POST", 201, () => staff.locator("#submit-action").click());
  await wait(staff, "Добавлено экземпляров — 1.");

  const page = await newPage();
  await visit(page, "/");
  assert.equal(await page.locator(".feature").count(), 3);
  assert.equal(await page.locator("#feature-lending").getAttribute("href"), "/account?next=%2Flending#login");
  const registration = await page.evaluate(async data => (await fetch("/users/register", {
    method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(data),
  })).status, { ...reader, email: reader.username + "@example.com" });
  assert.equal(registration, 201);
  if (dir) {
    await mkdir(dir, { recursive: true });
    await visit(page, "/");
    await page.screenshot({ path: resolve(dir, "01-home.png"), fullPage: true });
  }
  await visit(page, "/catalog");
  await page.locator("[data-search] [name=q]").fill(demoTitle);
  await page.getByRole("button", { name: "Найти", exact: true }).click();
  await page.getByRole("link", { name: demoTitle, exact: true }).click();
  assert.equal(new URL(page.url()).pathname, "/catalog/book/" + book.id);
  await stock(page, book.id, 1);
  await page.getByRole("link", { name: "Войти для бронирования" }).click();
  await login(page, reader);
  await page.waitForURL(base + "/catalog/book/" + book.id);
  const reservation = await checkResponse(page, "/lending/reservations", "POST", 201,
    () => page.getByRole("button", { name: "Забронировать", exact: true }).click());
  assert.equal(reservation.status, "ready");
  await visit(page, "/lending");
  await page.locator("#sections").getByRole("link", { name: "Мои брони" }).waitFor();
  await page.locator("#sections").getByRole("link", { name: "Мои выдачи" }).waitFor();
  assert.equal(await page.locator("#sections").getByRole("link", { name: "Экземпляры" }).count(), 0);

  await visit(staff, "/lending#reservations");
  await staff.locator("#filter-book_id").fill(String(book.id));
  await staff.locator("#filters").getByRole("button", { name: "Найти" }).click();
  await staff.locator("#rows tr").filter({ hasText: demoTitle }).getByRole("button", { name: "Выдать", exact: true }).click();
  const loan = await checkResponse(staff, "/lending/loans", "POST", 201, () => staff.locator("#submit-action").click());
  assert.equal(loan.reservation_id, reservation.id);
  await staff.getByRole("heading", { name: "Текущие выдачи" }).waitFor();
  await stock(page, book.id, 0);
  await staff.getByRole("heading", { name: "Текущие выдачи" }).waitFor();
  await staff.locator("#rows tr").filter({ hasText: demoTitle }).getByRole("button", { name: "Вернуть", exact: true }).click();
  const returned = await checkResponse(staff, "/lending/loans/" + loan.id + "/return", "POST", 200,
    () => staff.locator("#submit-action").click());
  assert.equal(returned.status, "returned");
  await stock(page, book.id, 1);

  if (dir) {
    await visit(page, "/catalog");
    await page.locator("[data-search] [name=q]").fill(demoTitle);
    await page.getByRole("button", { name: "Найти", exact: true }).click();
    await page.getByText("Найдено: 1", { exact: true }).waitFor();
    await page.getByRole("link", { name: demoTitle, exact: true }).waitFor();
    await page.screenshot({ path: resolve(dir, "02-catalog.png"), fullPage: true });
    await visit(page, "/account");
    await wait(page, "Мой профиль");
    await page.screenshot({ path: resolve(dir, "03-account.png"), fullPage: true });
  }
  const mobile = await newPage({ width: 390, height: 844 });
  for (const path of ["/", "/catalog", "/catalog/book/" + book.id, "/catalog/staff", "/account", "/lending",
    "/index.html", "/catalog/index.html", "/catalog/book.html?id=" + book.id, "/catalog/staff.html", "/users/index.html", "/lending/index.html"]) {
    await visit(mobile, path);
    assert.equal((await mobile.reload()).status(), 200, path);
    assert(await mobile.locator("header .brand").evaluate(() => document.documentElement.scrollWidth <= innerWidth), path);
  }
  for (const [path, status] of [["/catalog/books", 200], ["/users", 401], ["/lending/reservations", 401], ["/catalog/internal/test", 403]]) {
    assert.equal(await mobile.evaluate(async path => (await fetch(path)).status, path), status, path);
  }
  assert.deepEqual(failures, []);
  console.log(JSON.stringify({ demo: "book -> copy -> reservation -> issue -> return", stock: [1, 0, 1],
    routes: 12, reload: true, mobileWidth: 390, browser: browser.version() }));
} finally {
  await browser.close();
}
