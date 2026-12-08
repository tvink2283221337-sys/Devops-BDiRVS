import { check } from "k6";
import exec from "k6/execution";
import http from "k6/http";
import { Counter, Rate } from "k6/metrics";

const gateways = (__ENV.LAB_GATEWAYS || "").split(",").map(url => url.replace(/\/$/, ""));
const rate = Number(__ENV.LAB_RPS);
const seconds = Number(__ENV.LAB_SECONDS || 30);
const query = __ENV.LAB_SEARCH_TERM;
const preAllocatedVUs = Math.max(10, rate);
if (gateways.some(url => !url.startsWith("https://")) || !query ||
    !Number.isInteger(rate) || rate < 1 || rate > 56 ||
    !Number.isInteger(seconds) || seconds < 10) {
  throw new Error("Supply HTTPS LAB_GATEWAYS, LAB_SEARCH_TERM, LAB_RPS (1..56) and LAB_SECONDS (at least 10)");
}
const rejected = new Counter("gateway_429");
const errors = new Rate("catalog_errors");
const issued = new Counter("catalog_issued");

export const options = {
  insecureSkipTLSVerify: __ENV.LAB_ALLOW_SELF_SIGNED === "1",
  scenarios: {
    catalog: {
      executor: "constant-arrival-rate",
      rate, timeUnit: "1s", duration: seconds + "s",
      preAllocatedVUs, maxVUs: Math.max(20, rate * 2),
      gracefulStop: "10s",
    },
  },
  thresholds: {
    http_req_duration: ["p(95)<=2000"],
    catalog_errors: ["rate==0"],
    checks: ["rate==1"],
    catalog_issued: ["count>=" + rate * seconds],
    dropped_iterations: ["count==0"],
  },
  summaryTrendStats: ["avg", "p(95)", "max"],
};

export default function () {
  const gateway = gateways[exec.scenario.iterationInTest % gateways.length];
  issued.add(1);
  const response = http.get(gateway + "/catalog/books?q=" + encodeURIComponent(query),
    { timeout: "8s", tags: { name: "Catalog search" } });
  let valid = false;
  if (response.status === 200) {
    try {
      const page = response.json();
      valid = page.total > 0 && Array.isArray(page.items) && page.items.length > 0;
    } catch { /* Invalid JSON counts as a failed check. */ }
  }
  rejected.add(response.status === 429 ? 1 : 0);
  errors.add(!valid);
  check(valid, { "catalog returned matching items": Boolean });
}

export function handleSummary(data) {
  const stats = key => data.metrics[key]?.values || {};
  const count = stats("catalog_issued").count || 0;
  const duration = stats("http_req_duration");
  const report = {
    gateway_count: gateways.length, target_rps: rate, duration_seconds: seconds,
    preallocated_vus: preAllocatedVUs,
    sampled_peak_vus: stats("vus").max, allocated_vus: stats("vus_max").max, request_count: count, actual_rps: count / seconds,
    average_ms: duration.avg, p95_ms: duration["p(95)"],
    error_rate: stats("catalog_errors").rate, gateway_429: stats("gateway_429").count,
    check_rate: stats("checks").rate, dropped_iterations: stats("dropped_iterations").count || 0,
    thresholds: Object.fromEntries(Object.entries(data.metrics)
      .filter(([, metric]) => metric.thresholds)
      .map(([name, metric]) => [name, metric.thresholds])),
  };
  const json = JSON.stringify(report, null, 2) + "\n";
  return { stdout: json, [__ENV.LAB_RESULT || "gateway-smoke-result.json"]: json };
}
