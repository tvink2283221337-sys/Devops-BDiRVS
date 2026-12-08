import json
import secrets
import ssl
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from http.client import HTTPException
from pathlib import Path
from threading import Barrier
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen
from uuid import uuid4

BASE = "https://192.168.56.11:8080"
TLS = ssl.create_default_context(cafile="/opt/library/apps/certs/local-ca.crt")
DIRECT_REPLICAS = ("http://192.168.56.11:8003", "http://192.168.56.12:8003")

def call(method, path, status, *, data=None, token=None, mutation=False, base=BASE):
    headers = {"Accept": "application/json"}
    if data is not None:
        data = json.dumps(data).encode()
        headers["Content-Type"] = "application/json"
    if token:
        headers["Authorization"] = "Bearer " + token
    if mutation:
        headers["Idempotency-Key"] = str(uuid4())
    try:
        with urlopen(Request(base + path, headers=headers, method=method, data=data),
                     timeout=60, context=TLS) as response:
            code, body = response.status, response.read()
    except HTTPError as exc:
        code, body = exc.code, exc.read()
    if code != status:
        try:
            error_code = json.loads(body).get("error", {}).get("code", "UNCLASSIFIED")
        except (AttributeError, ValueError):
            error_code = "UNCLASSIFIED"
        raise RuntimeError(f"{method} {path}: HTTP {code} ({error_code}), expected {status}")
    return json.loads(body) if body else None

def login(account):
    return call("POST", "/users/login", 200, data={
        "username": account["username"], "password": account["password"]
    })["access_token"]

def register(name):
    account = {"username": name, "password": "Test-" + secrets.token_hex(20)}
    person = call("POST", "/users/register", 201, data={
        **account, "email": name + "@example.com", "first_name": "Integration", "last_name": "Test",
    })
    return {**account, "id": person["id"]}

def new_book(title, admin):
    book = call("POST", "/catalog/books", 201, token=admin, data={
        "title": title, "authors": ["Integration Test"], "genres": ["Integration"],
        "publication_year": 2024, "language": "English",
    })
    bid = book["id"]
    copy = call("POST", "/lending/copies", 201, token=admin, mutation=True, data={
        "book_id": bid, "quantity": 1, "condition": "good",
    })["items"][0]
    for _ in range(45):
        current = call("GET", f"/catalog/books/{bid}", 200)
        if current["stock"]["available"] == 1 and current["stock"]["total"] == 1:
            return {"book": bid, "copy": copy["id"], "title": title}
        time.sleep(1)
    raise RuntimeError("Initial copy did not reach Catalog")

def admin_session():
    settings = dict(line.split("=", 1) for line in Path("/opt/library/apps/.admin.env").read_text().splitlines()
                    if "=" in line and not line.startswith("#"))
    return login({"username": settings["ADMIN_USERNAME"], "password": settings["ADMIN_PASSWORD"]})

def browser():
    suffix = secrets.token_hex(5)
    admin = admin_session()
    reader = register(f"integration_reader_{suffix}")
    staff = register(f"integration_staff_{suffix}")
    call("PATCH", f"/users/{staff['id']}", 200, token=admin, data={"role": "librarian"})
    book = new_book(f"Integration UI {suffix}", admin)
    print(json.dumps({"reader": reader, "staff": staff, **book}))

def race():
    suffix = secrets.token_hex(5)
    admin = admin_session()
    book = new_book(f"Integration Race {suffix}", admin)
    bid = book["book"]
    print(f"race book={bid} copy={book['copy']}", flush=True)
    tokens = []
    for idx in range(100):
        reader = register(f"race_{suffix}_{idx:03}")
        tokens.append(login(reader))
        if (idx + 1) % 20 == 0:
            print(f"readers prepared={idx + 1}", flush=True)
        time.sleep(.25)
    gate = Barrier(101, timeout=30)
    def submit(token, replica):
        gate.wait()
        start = time.monotonic()
        try:
            res = call("POST", "/lending/reservations", 201, data={"book_id": bid},
                       token=token, mutation=True, base=replica)
            return (res["status"], start, time.monotonic() - start)
        except (RuntimeError, HTTPException, URLError, TimeoutError) as exc:
            status = str(exc) if isinstance(exc, RuntimeError) else type(exc).__name__
            return (status, start, time.monotonic() - start)
    with ThreadPoolExecutor(max_workers=100) as pool:
        futures = [pool.submit(submit, token, DIRECT_REPLICAS[idx % len(DIRECT_REPLICAS)])
                   for idx, token in enumerate(tokens)]
        gate.wait()
        results = [future.result() for future in futures]
    response = {}
    for result, _, _ in results:
        response[result] = response.get(result, 0) + 1
    starts = [start for _, start, _ in results]
    durations = sorted(duration for _, _, duration in results)
    print(json.dumps({"book": bid, "copy": book["copy"], "responses": response,
                      "start_spread_ms": round((max(starts)-min(starts))*1000, 1),
                      "p95_ms": round(durations[94]*1000, 1),
                      "average_ms": round(sum(durations)*1000/len(durations), 1)}, sort_keys=True))
    if response != {"ready": 1, "waiting": 99}:
        raise RuntimeError("Unexpected concurrent response distribution")

{"browser": browser, "race": race}[sys.argv[1]]()
