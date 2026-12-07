#!/usr/bin/env python3
"""Generate disposable, strong secrets for one isolated GitHub Actions runner."""
from pathlib import Path
from secrets import token_hex

file = Path('.env')
if file.exists():
    raise SystemExit('Refusing to replace existing .env')

values = {
    'POSTGRES_USER': 'postgres',
    'POSTGRES_PASSWORD': token_hex(24),
    'USERS_DB_USER': 'users_app',
    'USERS_DB_PASSWORD': token_hex(24),
    'CATALOG_DB_USER': 'catalog_app',
    'CATALOG_DB_PASSWORD': token_hex(24),
    'LENDING_DB_USER': 'lending_app',
    'LENDING_DB_PASSWORD': token_hex(24),
    'REDIS_PASSWORD': token_hex(24),
    'RABBITMQ_DEFAULT_USER': 'library_ci',
    'RABBITMQ_DEFAULT_PASS': token_hex(24),
    'JWT_SECRET': token_hex(32),
    'JWT_ALGORITHM': 'HS256',
    'INTERNAL_API_KEY': token_hex(32),
    'ADMIN_USERNAME': 'ciadmin',
    'ADMIN_EMAIL': 'ciadmin@example.com',
    'ADMIN_PASSWORD': 'CI-' + token_hex(20),
    'APP_PORT': '8080',
}
file.write_text(''.join(f'{key}={value}\n' for key, value in values.items()), encoding='utf-8')
file.chmod(0o600)
print('CI environment created. Secret values intentionally not printed.')
