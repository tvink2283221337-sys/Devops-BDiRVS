import asyncio
import json
import math
import os
import re
from datetime import UTC, datetime, timedelta
from typing import Annotated, Literal

import httpx
from fastapi import APIRouter, Depends, Query, Response
from pydantic import BaseModel, ConfigDict

from .security import admin

router = APIRouter(prefix="/users/monitoring", dependencies=[Depends(admin)])
SERVICES = ("users", "catalog", "lending")
SERVICE_PATTERN = "|".join(SERVICES)
INTERVALS = {"15m": 15, "1h": 60, "6h": 360}
LOG_LIMIT = 50
MAX_RESPONSE_BYTES = 2 * 1024 * 1024
APP_LABELS = (
    f'job="application-metrics",service=~"{SERVICE_PATTERN}",'
    'route!~"/health/.*|/metrics|/users/monitoring/.*"'
)
PROBE_LABELS = f'job="application-readiness",service=~"{SERVICE_PATTERN}"'
CONTAINER_SERVICE = "container_label_com_docker_compose_service"


class LogFilters(BaseModel):
    model_config = ConfigDict(extra="forbid")

    service: Literal["users", "catalog", "lending"] = "users"
    interval: Literal["15m", "1h", "6h"] = "15m"


def configured_url(value: str) -> httpx.URL:
    url = httpx.URL(value)
    if (url.scheme not in {"http", "https"} or not url.host or url.userinfo
            or url.query or url.fragment or "\\" in value or any(c.isspace() for c in value)):
        raise ValueError("Invalid monitoring URL")
    return url


def compose_project() -> str:
    project = os.getenv("MONITORING_COMPOSE_PROJECT", "").strip()
    if project and not re.fullmatch(r"[a-z0-9][a-z0-9_-]{0,62}", project):
        raise ValueError("Invalid monitoring Compose project")
    return project


async def query_source(source: str, path: str, params: dict, result_type: str) -> tuple[str, list]:
    base_url = os.getenv(f"MONITORING_{source}_URL", "").strip()
    if not base_url:
        return "disabled", []
    token = os.getenv(f"MONITORING_{source}_TOKEN", "").strip()
    headers = {"Accept": "application/json"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    try:
        url = configured_url(base_url)
        url = url.copy_with(path=url.path.rstrip("/") + path)
        async with asyncio.timeout(5), httpx.AsyncClient(trust_env=False) as client:
            async with client.stream("GET", url, params=params, headers=headers) as response:
                response.raise_for_status()
                body = bytearray()
                async for chunk in response.aiter_bytes(chunk_size=65536):
                    body.extend(chunk)
                    if len(body) > MAX_RESPONSE_BYTES:
                        return "unavailable", []
        payload = json.loads(body)
        if payload["status"] == "success" and payload["data"]["resultType"] == result_type:
            results = payload["data"]["result"]
            if isinstance(results, list):
                return "ok", results
    except (TimeoutError, httpx.HTTPError, httpx.InvalidURL, KeyError, TypeError, ValueError):
        pass
    return "unavailable", []


def http_selector(metric: str, extra_labels: str = "") -> str:
    return f'{{__name__=~"({SERVICE_PATTERN})_http_{metric}",{APP_LABELS}{extra_labels}}}'


def summary_query(project: str) -> str:
    requests = f"sum by (service) (rate({http_selector('requests_total')}[5m]))"
    failures = http_selector("requests_total", ',status=~"5.."')
    failures = f"sum by (service) (rate({failures}[5m]))"
    durations = http_selector("request_duration_seconds_bucket")
    probes = f"up{{{PROBE_LABELS}}}"
    container = f'job="cadvisor",{CONTAINER_SERVICE}=~"{SERVICE_PATTERN}"'
    if project:
        container += f',container_label_com_docker_compose_project="{project}"'
    measures = {
        "readiness": (
            f"(probe_success{{{PROBE_LABELS}}} and on (service, instance) ({probes} == 1))"
            f" or (2 + 0 * ({probes} == 0))"
        ),
        "requests_per_second": requests,
        "error_percent": f"100 * ({failures} or on (service) (0 * {requests})) / ({requests} > 0)",
        "p95_ms": f"1000 * histogram_quantile(0.95, sum by (service, le) (rate({durations}[5m])))",
        "cpu_cores": f"sum by ({CONTAINER_SERVICE}) (rate(container_cpu_usage_seconds_total{{{container}}}[5m]))",
        "memory_bytes": f"sum by ({CONTAINER_SERVICE}) (container_memory_working_set_bytes{{{container}}})",
    }
    # Tag each subexpression so one instant query can return samples for all panels.
    return " or ".join(
        f'label_replace(({expression}), "measure", "{measure}", "", ".*")'
        for measure, expression in measures.items()
    )


def parse_summary(samples: list) -> list[dict]:
    values = {service: {"service": service, "replicas": [], "requests_per_second": None,
                        "error_percent": None, "p95_ms": None, "cpu_cores": None,
                        "memory_bytes": None} for service in SERVICES}
    for sample in samples:
        try:
            labels = sample["metric"]
            service = values[labels.get("service") or labels.get(CONTAINER_SERVICE)]
            measure = labels["measure"]
            value = float(sample["value"][1])
            if not math.isfinite(value) or value < 0:
                continue
            if measure == "readiness":
                replicas = service["replicas"]
                if len(replicas) < 12:
                    replicas.append({"instance": labels["instance"][:160], "node": labels.get("node", "")[:80],
                                     "ready": {0: False, 1: True}.get(value)})
            elif measure in service and measure not in {"service", "replicas"}:
                service[measure] = value
        except (AttributeError, IndexError, KeyError, OverflowError, TypeError, ValueError):
            continue
    for service in values.values():
        service["replicas"].sort(key=lambda replica: (replica["node"], replica["instance"]))
    return list(values.values())


def public_grafana_url() -> str | None:
    try:
        return str(configured_url(os.getenv("GRAFANA_PUBLIC_URL", "").strip()))
    except (ValueError, httpx.InvalidURL):
        return None


@router.get("/summary")
async def summary(response: Response):
    response.headers["Cache-Control"] = "no-store"
    try:
        query = summary_query(compose_project())
    except ValueError:
        status, samples = "unavailable", []
    else:
        status, samples = await query_source("PROMETHEUS", "/api/v1/query", {"query": query, "timeout": "3s"}, "vector")
    return {"status": status, "grafana_url": public_grafana_url(), "services": parse_summary(samples)}


def parse_logs(streams: list) -> list[dict]:
    entries = []
    for stream in streams:
        try:
            labels = stream["stream"]
            container = labels.get("container", "")[:120]
            node = labels.get("node", "")[:80]
            for timestamp, line in stream["values"]:
                if not isinstance(timestamp, str) or not re.fullmatch(r"[0-9]{1,20}", timestamp):
                    continue
                if isinstance(line, str):
                    entries.append({"timestamp_ns": timestamp, "container": container, "node": node, "line": line[:4000]})
        except (AttributeError, KeyError, TypeError, ValueError):
            continue
    return sorted(entries, key=lambda entry: int(entry["timestamp_ns"]), reverse=True)[:LOG_LIMIT]


@router.get("/logs")
async def logs(response: Response, filters: Annotated[LogFilters, Query()]):
    response.headers["Cache-Control"] = "no-store"
    try:
        project = compose_project()
    except ValueError:
        return {"status": "unavailable", "entries": [], "limit": LOG_LIMIT}
    selector = f'service="{filters.service}"'
    if project:
        selector += f',compose_project="{project}"'
    end = datetime.now(UTC)
    start = end - timedelta(minutes=INTERVALS[filters.interval])
    params = {"query": "{" + selector + "}", "start": start.isoformat(), "end": end.isoformat(),
              "direction": "backward", "limit": LOG_LIMIT}
    status, streams = await query_source("LOKI", "/loki/api/v1/query_range", params, "streams")
    return {"status": status, "entries": parse_logs(streams), "limit": LOG_LIMIT}
