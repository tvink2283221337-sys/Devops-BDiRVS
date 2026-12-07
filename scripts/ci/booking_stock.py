#!/usr/bin/env python3
"""CI: reservation, checkout and return must converge in Catalog via RabbitMQ."""
import json
import os
import secrets
import ssl
import time
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import Request, urlopen
from uuid import uuid4

BASE_URL = os.getenv('LIBRARY_TEST_BASE_URL', 'https://localhost:8080').rstrip('/')
TLS = ssl.create_default_context(cafile=str(Path('nginx/certs/local-ca.crt').resolve()))
STOCK_TIMEOUT_SECONDS = 90


def call(method, path, *, payload=None, bearer=None, key=None, expected=200):
    headers = {'Accept': 'application/json'}
    body = None
    if payload is not None:
        headers['Content-Type'] = 'application/json'
        body = json.dumps(payload).encode('utf-8')
    if bearer:
        headers['Authorization'] = 'Bearer ' + bearer
    if key:
        headers['Idempotency-Key'] = str(key)
    req = Request(BASE_URL + path, data=body, headers=headers, method=method)
    try:
        with urlopen(req, timeout=20, context=TLS) as response:
            status, raw = response.status, response.read()
    except HTTPError as exc:
        status, raw = exc.code, exc.read()
    if status != expected:
        # Never print credentials, tokens or request bodies in CI output.
        raise AssertionError(f'{method} {path}: HTTP {status}, expected {expected}; '
                             f'response={raw[:300].decode("utf-8", "replace")}')
    return json.loads(raw) if raw else None


def check(condition, message):
    if not condition:
        raise AssertionError(message)


def wait_stock(book_id, *, total, available, after_version=None, stage):
    """Wait for asynchronous outbox -> broker -> consumer -> Catalog convergence."""
    deadline = time.monotonic() + STOCK_TIMEOUT_SECONDS
    latest = None
    while time.monotonic() < deadline:
        data = call('GET', f'/catalog/books/{book_id}')
        latest = data.get('stock') or {}
        version = latest.get('version')
        is_newer = after_version is None or (isinstance(version, int) and version > after_version)
        if (latest.get('total') == total and latest.get('available') == available and is_newer):
            print(f'PASS {stage}: total={total}, available={available}, version={version}', flush=True)
            return version
        time.sleep(1.0)
    raise AssertionError(f'{stage}: Catalog stock did not converge within '
                         f'{STOCK_TIMEOUT_SECONDS}s; expected total={total}, '
                         f'available={available}, version>{after_version}; '
                         f'last observed={latest}')


def main():
    suffix = secrets.token_hex(6)
    reader_name = f'ci_stock_{suffix}'
    reader_password = 'CI-' + secrets.token_hex(18)

    reader = call('POST', '/users/register', expected=201, payload={
        'username': reader_name,
        'email': f'{reader_name}@example.com',
        'password': reader_password,
        'first_name': 'Stock',
        'last_name': 'CI',
    })
    reader_id = reader['id']
    reader_token = call('POST', '/users/login', payload={
        'username': reader_name, 'password': reader_password,
    })['access_token']
    admin_token = call('POST', '/users/login', payload={
        'username': os.environ['ADMIN_USERNAME'],
        'password': os.environ['ADMIN_PASSWORD'],
    })['access_token']

    book = call('POST', '/catalog/books', bearer=admin_token, expected=201, payload={
        'title': 'CI Reservation Stock ' + suffix,
        'authors': ['CI Author'], 'genres': ['Integration'],
        'publication_year': 2024, 'language': 'English',
    })
    book_id = book['id']
    copies = call('POST', '/lending/copies', bearer=admin_token, key=uuid4(), expected=201,
                  payload={'book_id': book_id, 'quantity': 1, 'condition': 'good'})
    copy_id = copies['items'][0]['id']
    check(copies['items'][0]['status'] == 'available', 'Fresh copy is not available')
    v1 = wait_stock(book_id, total=1, available=1, stage='copy.created')

    reservation = call('POST', '/lending/reservations', bearer=reader_token,
                       key=uuid4(), expected=201, payload={'book_id': book_id})
    check(reservation['reader_id'] == reader_id, 'Reservation reader mismatch')
    check(reservation['copy_id'] == copy_id, 'Reservation did not allocate the fresh copy')
    check(reservation['status'] == 'ready', 'Reservation should be ready')
    res_id = reservation['id']
    v2 = wait_stock(book_id, total=1, available=0, after_version=v1, stage='reservation.ready')

    loan = call('POST', '/lending/loans', bearer=admin_token, key=uuid4(), expected=201,
                payload={'reader_id': reader_id, 'copy_id': copy_id,
                         'reservation_id': res_id})
    check(loan['status'] == 'active', 'Loan should be active')
    check(loan['reservation_id'] == res_id, 'Loan not associated with reservation')
    loan_id = loan['id']
    v3 = wait_stock(book_id, total=1, available=0, after_version=v2, stage='loan.created')

    returned = call('POST', f'/lending/loans/{loan_id}/return', bearer=admin_token,
                    key=uuid4(), expected=200,
                    payload={'condition': 'good', 'note': 'CI returned'})
    check(returned['status'] == 'returned', 'Loan not returned')
    v4 = wait_stock(book_id, total=1, available=1, after_version=v3, stage='loan.returned')

    copies = call('GET', f'/lending/copies?book_id={book_id}', bearer=admin_token)
    check(len(copies['items']) == 1 and copies['items'][0]['status'] == 'available',
          'Returned copy not available in Lending')
    print(f'PASS booking + RabbitMQ stock convergence: book={book_id} copy={copy_id} '
          f'reservation={res_id} loan={loan_id} stock_versions={v1},{v2},{v3},{v4}',
          flush=True)


if __name__ == '__main__':
    main()
