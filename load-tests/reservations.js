import { check, fail, sleep } from "k6";
import exec from "k6/execution";
import { Counter, Rate } from "k6/metrics";
import { checked, request, seed, signIn, summary } from "./common.js";

const ready = new Counter("reservations_ready");
const waiting = new Counter("reservations_waiting");
const persisted = new Rate("lending_state_correct");
const privateData = new Rate("foreign_access_denied");
export const options = {
  setupTimeout: "5m", teardownTimeout: "2m",
  scenarios: { race: { executor: "per-vu-iterations", vus: 100, iterations: 1, maxDuration: "2m" } },
  thresholds: { checks: ["rate==1"], reservations_ready: ["count==1"], reservations_waiting: ["count==99"],
    lending_state_correct: ["rate==1"], foreign_access_denied: ["rate==1"] },
};
const bookId = seed.race_book_id;
const byBook = "?book_id=" + bookId + "&page_size=100";
export function setup() {
  const admin = signIn(__ENV.LOAD_ADMIN_USERNAME, __ENV.LOAD_ADMIN_PASSWORD).access_token;
  const copies = checked(request("GET", "/lending/copies" + byBook, admin), 200, "copies");
  if (copies.total !== 1 || copies.items[0].status !== "available") fail("Expected one available copy");
  const initial = checked(request("GET", "/lending/reservations" + byBook, admin), 200, "preflight");
  if (initial.total !== 0) fail("Race requires a fresh single-copy title without reservations");
  const readers = Array.from({ length: 100 }, (_, i) => {
    const session = signIn("load_reader_" + String(i + 1).padStart(5, "0"), __ENV.LOAD_READER_PASSWORD);
    return { id: session.user.id, token: session.access_token, key: crypto.randomUUID() };
  });
  if (new Set(readers.map(r => r.id)).size !== 100) fail("Expected 100 distinct readers");
  return { admin, copyId: copies.items[0].id, readers, startAt: Date.now() + 5000 };
}
export default function (data) {
  const reader = data.readers[exec.scenario.iterationInTest];
  const delay = (data.startAt - Date.now()) / 1000;
  if (delay > 0) sleep(delay);
  const response = request("POST", "/lending/reservations", reader.token, { book_id: bookId }, reader.key);
  let item = {};
  if (response.status === 201) item = response.json();
  ready.add(Number(item.status === "ready"));
  waiting.add(Number(item.status === "waiting"));
  check(response, { "reservation created for its reader and title": r =>
    r.status === 201 && item.reader_id === reader.id && item.book_id === bookId });
}
export function teardown(data) {
  const result = checked(request("GET", "/lending/reservations" + byBook, data.admin), 200, "verify reservations");
  const copies = checked(request("GET", "/lending/copies" + byBook, data.admin), 200, "verify inventory");
  const r = result.items.filter(x => x.status === "ready");
  const w = result.items.filter(x => x.status === "waiting");
  const ids = new Set(result.items.map(x => x.reader_id));
  const positions = w.map(x => x.queue_position).sort((a, b) => a - b);
  const valid = result.total === 100 && ids.size === 100 && data.readers.every(x => ids.has(x.id)) &&
    r.length === 1 && r[0].copy_id === data.copyId && w.length === 99 &&
    w.every(x => x.copy_id === null) && positions.every((p, i) => p === i + 1) &&
    copies.total === 1 && copies.items[0].status === "reserved";
  persisted.add(valid);
  check(valid, { "Lending stored one ready, 99 FIFO waiters and one reserved copy": Boolean });
  if (!valid) fail("Unexpected final Lending state");
  const owners = new Map(result.items.map(x => [x.reader_id, x]));
  for (let i = 0; i < data.readers.length; i++) {
    const actor = data.readers[i], other = data.readers[(i + 1) % 100];
    const mine = checked(request("GET", "/lending/reservations/my?page_size=100", actor.token), 200, "own list");
    const deny = request("POST", "/lending/reservations/" + owners.get(other.id).id + "/cancel", actor.token,
      undefined, crypto.randomUUID());
    const ok = mine.items.some(x => x.id === owners.get(actor.id).id) && mine.items.every(x => x.reader_id === actor.id) &&
      [403, 404].includes(deny.status);
    privateData.add(ok);
    check(ok, { "reader sees own records and cannot cancel another reader's reservation": Boolean });
    if (!ok) fail("Unexpected access to another user's reservation");
  }
}
export function handleSummary(data) { return summary(data, "reservations"); }
