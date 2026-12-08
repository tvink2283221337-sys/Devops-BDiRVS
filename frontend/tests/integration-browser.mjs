import assert from "node:assert/strict";
import { createHash, X509Certificate } from "node:crypto";
import { readFileSync } from "node:fs";
import { chromium } from "playwright";

const fixture = JSON.parse(readFileSync(new URL("./browser-fixture.json", import.meta.url)));
const cert = new X509Certificate(readFileSync(new URL("./server.crt", import.meta.url)));
const spki = createHash("sha256").update(cert.publicKey.export({ type: "spki", format: "der" })).digest("base64");
const base = process.env.BROWSER_GATEWAY || "https://localhost:19443";
const browser = await chromium.launch({ args: ["--ignore-certificate-errors-spki-list=" + spki] });
const errors = [];
const match = (response, path, method, status) => {
  return new URL(response.url()).pathname === path &&
    response.request().method() === method && response.status() === status;
};

async function newPage() {
  const context = await browser.newContext();
  const page = await context.newPage();
  page.on("response", response => {
    if (response.status() >= 400 && response.status() !== 401) console.warn(response.status(), new URL(response.url()).pathname);
  });
  page.on("pageerror", error => errors.push(error.message));
  return page;
}

async function login(page, account) {
  await page.goto(base + "/users/index.html#login");
  const form = page.locator("#login");
  await form.locator("[name=username]").fill(account.username);
  await form.locator("[name=password]").fill(account.password);
  const [response] = await Promise.all([
    page.waitForResponse(res => match(res, "/users/login", "POST", 200)),
    form.getByRole("button", { name: "Войти", exact: true }).click(),
  ]);
  await page.getByRole("heading", { name: "Мой профиль" }).waitFor();
  const session = await response.json();
  const cookie = (await page.context().cookies()).find(c => c.name === "refresh_token");
  assert(cookie?.httpOnly && cookie.secure && cookie.sameSite === "Strict" && cookie.path === "/users");
  const persisted = await page.evaluate(({ access, refresh }) => {
    const values = [...Object.values(localStorage), ...Object.values(sessionStorage), document.cookie];
    return values.some(value => value.includes(access) || value.includes(refresh));
  }, { access: session.access_token, refresh: cookie.value });
  assert.equal(persisted, false);
}

async function stock(page, available, newerThan = -1) {
  const until = Date.now() + 45000;
  const path = "/catalog/books/" + fixture.book;
  while (Date.now() < until) {
    const [response] = await Promise.all([
      page.waitForResponse(res => match(res, path, "GET", 200)),
      page.goto(base + "/catalog/book.html?id=" + fixture.book),
    ]);
    const book = await response.json();
    if (book.stock.available === available && book.stock.total === 1 && book.stock.version > newerThan) {
      await page.getByRole("heading", { name: fixture.title }).waitFor();
      return book.stock.version;
    }
    await page.waitForTimeout(900);
  }
  throw Error("Catalog stock failed to converge");
}

try {
  const reader = await newPage();
  await reader.goto(base + "/");
  await reader.getByRole("heading", { level: 1 }).waitFor();
  assert.equal(await reader.evaluate(async () => (await fetch("/users/me")).status), 401);
  await login(reader, fixture.reader);
  const listing = Promise.all([
    reader.waitForResponse(res => match(res, "/users/refresh", "POST", 200)),
    reader.goto(base + "/catalog/index.html"),
  ]);
  await listing;
  await reader.locator("[data-search] [name=q]").fill(fixture.title);
  await reader.getByRole("button", { name: "Найти", exact: true }).click();
  await reader.getByRole("link", { name: fixture.title }).click();
  await reader.getByRole("heading", { name: fixture.title }).waitFor();
  const v1 = await stock(reader, 1);

  const attempts = [];
  await reader.route("**/lending/reservations", async route => {
    const req = route.request();
    if (req.method() !== "POST") { await route.continue(); return; }
    const headers = await req.allHeaders();
    attempts.push(headers["idempotency-key"]);
    if (attempts.length === 1) headers.authorization = "Bearer expired-test-token";
    await route.continue({ headers });
  });
  const [first, , booked] = await Promise.all([
    reader.waitForResponse(res => match(res, "/lending/reservations", "POST", 401)),
    reader.waitForResponse(res => match(res, "/users/refresh", "POST", 200)),
    reader.waitForResponse(res => match(res, "/lending/reservations", "POST", 201)),
    reader.getByRole("button", { name: "Забронировать", exact: true }).click(),
  ]);
  assert.equal(first.status(), 401);
  const reservation = await booked.json();
  assert.equal(reservation.status, "ready");
  assert.equal(reservation.copy_id, fixture.copy);
  assert.equal(attempts.length, 2);
  assert.match(attempts[0], /^[a-f0-9-]{36}$/);
  assert.equal(attempts[0], attempts[1]);
  await reader.getByText("Бронь готова.").waitFor();
  const v2 = await stock(reader, 0, v1);

  const staff = await newPage();
  await login(staff, fixture.staff);
  await staff.goto(base + "/lending/index.html#reservations");
  await staff.locator("#filter-book_id").fill(String(fixture.book));
  await staff.locator("#filters").getByRole("button", { name: "Найти" }).click();
  const row = staff.locator("#rows tr").filter({ hasText: fixture.title });
  await row.getByRole("button", { name: "Выдать", exact: true }).click();
  const [issued] = await Promise.all([
    staff.waitForResponse(res => match(res, "/lending/loans", "POST", 201)),
    staff.locator("#submit-action").click(),
  ]);
  const loan = await issued.json();
  assert.equal(loan.reservation_id, reservation.id);
  assert.equal(loan.status, "active");
  const v3 = await stock(reader, 0, v2);
  await staff.getByRole("heading", { name: "Текущие выдачи" }).waitFor();
  await staff.locator("#filter-reader_id").fill(String(fixture.reader.id));
  await staff.locator("#filters").getByRole("button", { name: "Найти" }).click();
  const loanRow = staff.locator("#rows tr").filter({ hasText: fixture.title });
  await loanRow.getByRole("button", { name: "Вернуть", exact: true }).click();
  const [returned] = await Promise.all([
    staff.waitForResponse(res => match(res, "/lending/loans/" + loan.id + "/return", "POST", 200)),
    staff.locator("#submit-action").click(),
  ]);
  assert.equal((await returned.json()).status, "returned");
  const v4 = await stock(reader, 1, v3);
  await staff.getByRole("heading", { name: "История выдач" }).waitFor();
  await staff.locator("#filter-reader_id").fill(String(fixture.reader.id));
  await staff.locator("#filters").getByRole("button", { name: "Найти" }).click();
  await staff.locator("#rows tr").filter({ hasText: fixture.title }).waitFor();

  await reader.goto(base + "/lending/index.html#history");
  await reader.locator("#rows tr").filter({ hasText: fixture.title }).waitFor();
  await reader.getByRole("button", { name: "Выйти" }).click();
  await reader.waitForURL(base + "/");
  assert.equal(await reader.evaluate(async () => (await fetch("/users/me")).status), 401);
  assert.deepEqual(errors, []);
  console.log(JSON.stringify({ browser: browser.version(), book: fixture.book, copy: fixture.copy,
    reservation: reservation.id, loan: loan.id, stock: [1,0,0,1], versions: [v1,v2,v3,v4],
    retry: [401,200,201], idempotencyKeyPreserved: true, loginRoles: ["reader", "librarian"], logout401: true }));
} finally {
  await browser.close();
}
