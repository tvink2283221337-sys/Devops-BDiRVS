#!/usr/bin/env python3
"""Isolated end-to-end check: auth -> book -> copy -> loan -> return."""
import json
import os
import secrets
import ssl
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import Request, urlopen
from uuid import uuid4

BASE_URL = 'https://localhost:8080'
TLS = ssl.create_default_context(cafile=str(Path('nginx/certs/local-ca.crt').resolve()))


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
    request = Request(BASE_URL + path, data=body, headers=headers, method=method)
    try:
        with urlopen(request, timeout=20, context=TLS) as response:
            status, raw = response.status, response.read()
    except HTTPError as exc:
        status, raw = exc.code, exc.read()
    if status != expected:
        # Don't print request bodies or Authorization tokens into CI logs.
        raise AssertionError(f'{method} {path}: expected HTTP {expected}, received HTTP {status}; '
                             f'response: {raw[:350].decode("utf-8", "replace")}')
    if not raw:
        return None
    try:
        return json.loads(raw)
    except ValueError:
        return raw.decode('utf-8', 'replace')


def check(condition, message):
    if not condition:
        raise AssertionError(message)


def main():
    admin_password = os.environ['ADMIN_PASSWORD']
    admin_username = os.environ['ADMIN_USERNAME']

    result = call('GET', '/catalog/books')
    check('items' in result, 'Catalog listing unavailable')

    suffix = secrets.token_hex(5)
    reader_name = 'ci_reader_' + suffix
    reader_password = 'CI-reader-' + secrets.token_hex(12)
    reader = call('POST', '/users/register', payload={
        'username': reader_name,
        'email': f'{reader_name}@example.com',
        'password': reader_password,
        'first_name': 'CI',
        'last_name': 'Test',
    }, expected=201)
    reader_id = reader['id']
    reader_login = call('POST', '/users/login', payload={
        'username': reader_name, 'password': reader_password,
    })
    reader_token = reader_login['access_token']

    admin_login = call('POST', '/users/login', payload={
        'username': admin_username, 'password': admin_password,
    })
    admin_token = admin_login['access_token']
    check(admin_login['user']['role'] == 'admin', 'Bootstrap administrator lacks admin role')

    call('GET', '/catalog/staff/books', bearer=reader_token, expected=403)
    call('GET', f'/users/internal/readers/{reader_id}', expected=403)
    call('GET', '/catalog/staff/books', bearer=admin_token)

    book = call('POST', '/catalog/books', bearer=admin_token, expected=201, payload={
        'title': 'CI Integration Book ' + suffix,
        'authors': ['CI Test Author'],
        'genres': ['Technology'],
        'publication_year': 2024,
        'language': 'English',
    })
    book_id = book['id']
    call('GET', f'/catalog/books/{book_id}')

    copy_payload = {'book_id': book_id, 'quantity': 1, 'condition': 'good'}
    copy_key = uuid4()
    created = call('POST', '/lending/copies', bearer=admin_token, key=copy_key,
                   payload=copy_payload, expected=201)
    copy_id = created['items'][0]['id']
    check(created['items'][0]['status'] == 'available', 'New copy not available')

    replay = call('POST', '/lending/copies', bearer=admin_token, key=copy_key,
                  payload=copy_payload, expected=201)
    check(replay['items'][0]['id'] == copy_id, 'Idempotency replay created another copy')

    loan = call('POST', '/lending/loans', bearer=admin_token, key=uuid4(),
                payload={'reader_id': reader_id, 'copy_id': copy_id}, expected=201)
    loan_id = loan['id']
    check(loan['status'] == 'active', 'Loan must be active')
    copies = call('GET', f'/lending/copies?book_id={book_id}', bearer=admin_token)
    check(len(copies['items']) == 1 and copies['items'][0]['status'] == 'loaned',
          'Copy not marked as loaned')
    mine = call('GET', '/lending/loans/my', bearer=reader_token)
    check(any(item['id'] == loan_id for item in mine['items']),
          'Issued loan missing from reader history')

    returned = call('POST', f'/lending/loans/{loan_id}/return', bearer=admin_token,
                    key=uuid4(), payload={'condition': 'good', 'note': 'CI returned'}, expected=200)
    check(returned['status'] == 'returned' and returned['returned_at'] is not None,
          'Loan not marked as returned')
    copies = call('GET', f'/lending/copies?book_id={book_id}', bearer=admin_token)
    check(copies['items'][0]['status'] == 'available', 'Copy not available after return')

    print('PASS: HTTPS gateway, role checks, public/internal protection,')
    print('      registration, admin login, catalog, copy idempotency,')
    print('      loan, reader history and return.')
    print(f'CI test data: book_id={book_id}, copy_id={copy_id}, loan_id={loan_id}')


if __name__ == '__main__':
    main()
