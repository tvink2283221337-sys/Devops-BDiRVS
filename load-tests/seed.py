"""Populate a dedicated integration stand through its public HTTPS APIs."""
import argparse
import json
import os
from pathlib import Path
import ssl
import time
from urllib.error import HTTPError
from urllib.parse import urlencode, urlsplit
from urllib.request import Request, urlopen
from uuid import NAMESPACE_URL, uuid5

READERS, TITLES, COPIES = 20_000, 50_000, 150_000


def reader(n, password):
    return {"username": f"load_reader_{n:05}", "email": f"reader{n:05}@example.org",
            "password": password, "first_name": "Читатель", "last_name": f"Тестовый-{n:05}"}


SUBJECTS = ("История", "Математика", "Литература", "Физика", "География", "Информатика")


def book(n):
    return {"title": f"Фонд-{n:05} · {SUBJECTS[(n - 1) % len(SUBJECTS)]}",
            "authors": [f"Тестовый Автор {n % 500:03}"], "genres": ["Учебная литература"],
            "publication_year": 2000 + n % 24, "language": "ru"}


def quantity(n):
    # Preserve the full 150k while reserving one single-copy title for the race.
    return 1 if n == 1 else 5 if n == 2 else 3


class Gateway:
    def __init__(self, base, ca):
        url = urlsplit(base)
        if url.scheme != "https" or not url.netloc or url.path not in ("", "/") or url.username or url.query or url.fragment:
            raise ValueError("GATEWAY_URL must be an HTTPS origin")
        self.base = base.rstrip("/")
        self.context = ssl.create_default_context(cafile=ca)
        self.token = None

    def send(self, path, method="GET", data=None, key=None, public=False, retry_auth=True):
        headers = {"Accept": "application/json"}
        if self.token and not public:
            headers["Authorization"] = "Bearer " + self.token
        if key:
            headers["Idempotency-Key"] = str(key)
        payload = None
        if data is not None:
            headers["Content-Type"] = "application/json"
            payload = json.dumps(data).encode()
        request = Request(self.base + path, data=payload, method=method, headers=headers)
        try:
            with urlopen(request, context=self.context, timeout=15) as response:
                return json.load(response)
        except HTTPError as exc:
            if exc.code == 401 and retry_auth and not public and self.token:
                self.login()
                # Retried only after a definitive authentication rejection.
                return self.send(path, method, data, key, retry_auth=False)
            raise

    def login(self):
        session = self.send("/users/login", "POST", {"username": os.environ["LOAD_ADMIN_USERNAME"],
                            "password": os.environ["LOAD_ADMIN_PASSWORD"]}, public=True)
        if session["user"]["role"] != "admin":
            raise RuntimeError("Seed requires a test stand administrator")
        self.token = session["access_token"]


def ensure_reader(api, n, password):
    data = reader(n, password)
    try:
        api.send("/users/register", "POST", data, public=True)
    except HTTPError as exc:
        if exc.code != 409:
            raise
        existing = api.send("/users?" + urlencode({"q": data["username"], "role": "reader", "is_active": "true"}))
        if not any(u["username"] == data["username"] and u["email"] == data["email"] for u in existing["items"]):
            raise RuntimeError(f"Conflicting account {n}") from exc


def ensure_book(api, n):
    data = book(n)
    query = urlencode({"q": f"Фонд-{n:05}", "page_size": 100})
    found = api.send("/catalog/staff/books?" + query)
    matches = [item for item in found["items"] if item["title"] == data["title"]]
    if len(matches) > 1 or (matches and matches[0]["archived_at"]):
        raise RuntimeError(f"Duplicate or archived seed title {n}")
    item = matches[0] if matches else api.send("/catalog/books", "POST", data)
    bid = item["id"]
    copies = api.send("/lending/copies?" + urlencode({"book_id": bid, "page_size": 1}))["total"]
    expected = quantity(n)
    if copies == 0:
        api.send("/lending/copies", "POST", {"book_id": bid, "quantity": expected, "condition": "good"},
                 key=uuid5(NAMESPACE_URL, f"library-seed-v1/copies/{bid}"))
    elif copies != expected:
        raise RuntimeError(f"Unexpected number of copies for title {bid}: {copies}")
    return bid


def verify(api, ids):
    found_readers = set()
    page = 1
    while True:
        result = api.send("/users/readers?" + urlencode({"q": "load_reader_", "page_size": 100, "page": page}))
        for item in result["items"]:
            if item["is_active"] and item["email"] == f"reader{item['username'][-5:]}@example.org":
                found_readers.add(item["username"])
        if page * 100 >= result["total"]:
            break
        page += 1
    if any(f"load_reader_{n:05}" not in found_readers for n in range(1, READERS + 1)):
        raise RuntimeError("Missing synthetic readers")
    if len(set(ids)) != TITLES:
        raise RuntimeError("Expected 50000 distinct titles")
    total = 0
    for n, bid in enumerate(ids, start=1):
        expected = quantity(n)
        copies = api.send(f"/lending/copies?book_id={bid}&page_size=100")
        if copies["total"] != expected or len(copies["items"]) != expected or any(
                c["book_id"] != bid or c["status"] != "available" for c in copies["items"]):
            raise RuntimeError(f"Lending state differs for book {bid}; use a clean test stand")
        deadline = time.monotonic() + 90
        while True:
            stock = api.send(f"/catalog/books/{bid}")["stock"]
            if stock["total"] == stock["available"] == expected and stock["version"] > 0:
                break
            if time.monotonic() >= deadline:
                raise RuntimeError(f"Catalog stock has not caught up for book {bid}")
            time.sleep(1)
        total += expected
    if total != COPIES:
        raise RuntimeError("Expected 150000 copies")
    return {"readers": READERS, "titles": TITLES, "copies": total, "race_book_id": ids[0],
            "gateway": api.base, "search_terms": list(SUBJECTS)}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--test-stand", action="store_true", required=True,
                        help="confirm that the destination is a dedicated synthetic-data stand")
    parser.add_argument("--output", default="seed-manifest.json")
    args = parser.parse_args()
    password = os.environ["LOAD_READER_PASSWORD"]
    if not 8 <= len(password) <= 128 or password == os.environ["LOAD_ADMIN_PASSWORD"]:
        parser.error("Use separate test-only passwords of appropriate length")
    api = Gateway(os.environ["GATEWAY_URL"], os.getenv("TLS_CA_FILE"))
    api.login()
    for n in range(1, READERS + 1):
        ensure_reader(api, n, password)
        if n % 1000 == 0:
            print(f"Readers: {n}/{READERS}", flush=True)
    ids = []
    for n in range(1, TITLES + 1):
        ids.append(ensure_book(api, n))
        if n % 1000 == 0:
            print(f"Titles: {n}/{TITLES}", flush=True)
    manifest = verify(api, ids)
    path = Path(args.output)
    temp = path.with_suffix(".tmp")
    temp.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    temp.replace(path)
    print(f"Verified {READERS} readers, {TITLES} titles, {COPIES} copies")


if __name__ == "__main__":
    main()
