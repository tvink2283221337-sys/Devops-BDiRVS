import json
import ssl
import time
import uuid
import secrets
import urllib.request
import urllib.error
from concurrent.futures import ThreadPoolExecutor

G1 = "https://192.168.56.11:8080"
G2 = "https://192.168.56.12:8080"

ctx = ssl.create_default_context(
    cafile="/opt/library/apps/certs/local-ca.crt"
)

def request(base, path, method="GET", data=None, token=None, key=None):
    headers = {"Content-Type": "application/json"}

    if token:
        headers["Authorization"] = "Bearer " + token

    if key:
        headers["Idempotency-Key"] = key

    body = json.dumps(data).encode() if data is not None else None

    req = urllib.request.Request(
        base + path,
        data=body,
        headers=headers,
        method=method
    )

    try:
        with urllib.request.urlopen(req, context=ctx, timeout=15) as response:
            raw = response.read()
            return json.loads(raw) if raw else {}
    except urllib.error.HTTPError as error:
        print("FAILED:", method, path, error.code)
        raise SystemExit(1)

def wait_stock(book_id, expected_total, expected_available):
    for attempt in range(30):
        book = request(G2, f"/catalog/books/{book_id}")
        stock = book.get("stock") or {}

        if (
            stock.get("total") == expected_total
            and stock.get("available") == expected_available
        ):
            print("CATALOG STOCK:", json.dumps(stock))
            return stock

        time.sleep(2)

    raise SystemExit("FAILED: Catalog stock was not updated")

admin = {}

with open("/opt/library/apps/.admin.env") as file:
    for line in file:
        if "=" in line and not line.startswith("#"):
            k, v = line.strip().split("=", 1)
            admin[k] = v

token = request(G1, "/users/login", "POST", {
    "username": admin["ADMIN_USERNAME"],
    "password": admin["ADMIN_PASSWORD"]
})["access_token"]

print("ADMIN LOGIN: OK")

suffix = uuid.uuid4().hex[:10]

book = request(G1, "/catalog/books", "POST", {
    "title": "DevOps Worker Test " + suffix,
    "authors": ["Infrastructure Test"],
    "genres": ["Testing"],
    "publication_year": 2026,
    "language": "en"
}, token)

book_id = book["id"]

print("BOOK ID:", book_id)

copies = request(G2, "/lending/copies", "POST", {
    "book_id": book_id,
    "quantity": 1,
    "condition": "good"
}, token, str(uuid.uuid4()))

print("COPY ID:", copies["items"][0]["id"])

wait_stock(book_id, 1, 1)

readers = []

for i in range(2):
    username = f"devops_{suffix}_{i}"
    password = "Aa1!" + secrets.token_hex(12)

    reader = request(G1, "/users/register", "POST", {
        "username": username,
        "email": username + "@example.com",
        "password": password,
        "first_name": "DevOps",
        "last_name": "Test"
    })

    reader_token = request(G2, "/users/login", "POST", {
        "username": username,
        "password": password
    })["access_token"]

    readers.append((reader["id"], reader_token))

    print("READER CREATED:", reader["id"])

keys = [str(uuid.uuid4()), str(uuid.uuid4())]

def reserve(i):
    gateway = G1 if i == 0 else G2

    return request(
        gateway,
        "/lending/reservations",
        "POST",
        {"book_id": book_id},
        readers[i][1],
        keys[i]
    )

with ThreadPoolExecutor(max_workers=2) as executor:
    results = list(executor.map(reserve, [0, 1]))

for result in results:
    print(
        "RESERVATION:",
        result["id"],
        "STATUS:", result["status"],
        "COPY:", result.get("copy_id")
    )

statuses = sorted(r["status"] for r in results)

assert statuses == ["ready", "waiting"], statuses

print("CONCURRENT RESERVATIONS: PASS")

wait_stock(book_id, 1, 0)

repeated = request(
    G2,
    "/lending/reservations",
    "POST",
    {"book_id": book_id},
    readers[0][1],
    keys[0]
)

assert repeated["id"] == results[0]["id"]

print("IDEMPOTENCY: PASS")
print("ALL TESTS PASSED")
print("TEST BOOK ID:", book_id)
