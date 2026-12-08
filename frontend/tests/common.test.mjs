import assert from "node:assert/strict";
import test from "node:test";

globalThis.location = new URL("https://library.test/");
const { api, getUser, login, logout, restoreSession } = await import("../assets/common.js");
function reply(body, status = 200) { return Response.json(body, { status }); }
function session(token) { return { access_token: token, user: { id: 1, role: "reader" } }; }

test("parallel 401s share one rotation and keep each original mutation key", async () => {
  let rotations = 0;
  const counters = new Map();
  globalThis.fetch = async (url, config) => {
    if (url.pathname === "/users/login") return reply(session("old"));
    if (url.pathname === "/users/refresh") {
      rotations++;
      await new Promise(resolve => setTimeout(resolve, 10));
      return reply(session("new"));
    }
    const key = config.headers["Idempotency-Key"];
    const attempts = counters.get(key) || [];
    attempts.push([config.headers.Authorization, config.body]);
    counters.set(key, attempts);
    return config.headers.Authorization === "Bearer new" ? reply({ id: 7 }) : reply({ error: {} }, 401);
  };
  await login("reader", "password");
  const op = { method: "POST", body: { book_id: 11 } };
  await Promise.all([api("/lending/reservations", op), api("/lending/reservations", op)]);
  assert.equal(rotations, 1);
  assert.equal(counters.size, 2);
  for (const [key, attempts] of counters) {
    assert.match(key, /^[a-f0-9-]{36}$/);
    assert.deepEqual(attempts, [["Bearer old", '{"book_id":11}'], ["Bearer new", '{"book_id":11}']]);
  }
});

test("guest restore, public catalog and formatted errors", async () => {
  globalThis.fetch = async url => url.pathname === "/catalog/books" ? reply({ items: [] }) :
    reply({ error: { code: "INVALID_SESSION", message: "Нужен вход", details: {} } }, 401);
  assert.equal(await restoreSession(), null);
  assert.deepEqual(await api("/catalog/books"), { items: [] });
  await assert.rejects(api("/users/me"), { status: 401, code: "INVALID_SESSION", message: "Нужен вход" });
  await assert.rejects(api("https://other.test/"), /локального API/);
});

test("session stays local and logout accepts 204", async () => {
  globalThis.fetch = async url => url.pathname === "/users/login" ? reply(session("valid")) : new Response(null, { status: 204 });
  await login("reader", "password");
  assert.equal(getUser().role, "reader");
  await logout();
  assert.equal(getUser(), null);
});

test("retry stops after one refresh and preserves supplied key", async () => {
  let tries = 0, refresh = 0;
  globalThis.fetch = async (url, config) => {
    if (url.pathname === "/users/login") return reply(session("old"));
    if (url.pathname === "/users/refresh") { refresh++; return reply(session("new")); }
    assert.equal(config.headers["Idempotency-Key"], "77d4f3f4-d265-461a-9016-97a909435384");
    tries++;
    return reply({ error: { message: "Доступ закрыт" } }, 401);
  };
  await login("reader", "password");
  await assert.rejects(api("/lending/reservations", { method: "POST", body: { book_id: 1 },
    idempotencyKey: "77d4f3f4-d265-461a-9016-97a909435384" }), { status: 401 });
  assert.equal(tries, 2);
  assert.equal(refresh, 1);
});

test("login return points only to supported local UI pages", async () => {
  const { accountReturn, loginLink } = await import("../assets/common.js");
  assert.equal(accountReturn("/catalog/book/42"), "/catalog/book/42");
  assert.equal(accountReturn("/lending"), "/lending");
  assert.equal(loginLink("/catalog/book/42"), "/account?next=%2Fcatalog%2Fbook%2F42#login");
  for (const value of ["//example.org", "https://example.org", "/users/logout", "/catalog/book/0", "/catalog/book/42\n", "/catalog/book/2?redirect=1", null]) {
    assert.equal(accountReturn(value), null);
  }
});
