import { check } from "k6";
import exec from "k6/execution";
import { Counter, Rate, Trend } from "k6/metrics";
import { request, seed, summary } from "./common.js";

const seconds = Number(__ENV.SEARCH_SECONDS || 60);
if (!Number.isInteger(seconds) || seconds <= 0) throw Error("SEARCH_SECONDS must be a positive integer");
const issued = new Counter("search_requests");
const errors = new Rate("search_errors");
const latency = new Trend("search_duration_ms", true);
export const options = {
  scenarios: { search: { executor: "constant-arrival-rate", rate: 56, timeUnit: "1s",
    duration: seconds + "s", preAllocatedVUs: 120, maxVUs: 300 } },
  thresholds: { search_duration_ms: ["p(95)<=2000"], search_errors: ["rate==0"],
    search_requests: [`count>=${56 * seconds}`], dropped_iterations: ["count==0"] },
  summaryTrendStats: ["avg", "p(95)", "max"],
};
export default function () {
  const term = seed.search_terms[exec.scenario.iterationInTest % seed.search_terms.length];
  issued.add(1);
  const response = request("GET", "/catalog/books?q=" + encodeURIComponent(term));
  let valid = false;
  if (response.status === 200) {
    try { const result = response.json(); valid = result.total > 0 && result.items.length > 0; } catch { /* measured below */ }
  }
  latency.add(response.timings.duration);
  errors.add(!valid);
  check(valid, { "search returned matching catalog items": Boolean });
}
export function handleSummary(data) {
  const outputs = summary(data, "search");
  const report = JSON.parse(outputs.stdout);
  report.duration_seconds = seconds;
  report.actual_rps = data.metrics.search_requests.values.count / seconds;
  const json = JSON.stringify(report, null, 2) + "\n";
  return { stdout: json, "search-result.json": json };
}
