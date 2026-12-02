import http from "k6/http";
import { fail } from "k6";

export const seed = JSON.parse(open(__ENV.SEED_MANIFEST || "./seed-manifest.json"));
export const base = (__ENV.GATEWAY_URL || seed.gateway).replace(/\/$/, "");
if (!base.startsWith("https://") || base !== seed.gateway || seed.readers !== 20000 ||
    seed.titles !== 50000 || seed.copies !== 150000) throw Error("Required verified seed manifest for this HTTPS stand");

export function request(method, path, token, body, key) {
  const headers = { Accept: "application/json" };
  if (token) headers.Authorization = "Bearer " + token;
  if (body !== undefined) headers["Content-Type"] = "application/json";
  if (key) headers["Idempotency-Key"] = key;
  return http.request(method, base + path, body === undefined ? null : JSON.stringify(body), { headers, redirects: 0 });
}
export function checked(response, status, operation) {
  if (response.status !== status) fail(`${operation}: HTTP ${response.status}`);
  return response.json();
}
export function signIn(username, password) {
  return checked(request("POST", "/users/login", null, { username, password }), 200, "login");
}
export function summary(data, name) {
  const report = { scenario: name, measured_at: new Date().toISOString(), gateway: base, metrics: {} };
  for (const [key, metric] of Object.entries(data.metrics)) {
    report.metrics[key] = { values: metric.values, thresholds: metric.thresholds };
  }
  const output = JSON.stringify(report, null, 2) + "\n";
  return { stdout: output, [name + "-result.json"]: output };
}
