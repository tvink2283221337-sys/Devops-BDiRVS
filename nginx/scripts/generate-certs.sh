#!/bin/sh
set -eu
umask 077

for file in local-ca.key local-ca.crt server.key server.crt; do
  if [ -e "/certs/$file" ]; then
    echo "Refusing to overwrite /certs/$file. Keep old local keys or remove them intentionally." >&2
    exit 1
  fi
done

apk add --no-cache openssl >/dev/null
openssl req -x509 -new -nodes -sha256 -days 365 \
  -newkey rsa:3072 -keyout /certs/local-ca.key -out /certs/local-ca.crt \
  -subj "/CN=Devops-BDiRVS Local Development CA" \
  -addext "basicConstraints=critical,CA:TRUE" \
  -addext "keyUsage=critical,keyCertSign,cRLSign" 2>/dev/null

openssl req -new -nodes -newkey rsa:2048 \
  -keyout /certs/server.key -out /tmp/server.csr \
  -subj "/CN=localhost" 2>/dev/null

cat >/tmp/server.ext <<'EXT'
basicConstraints=critical,CA:FALSE
keyUsage=critical,digitalSignature,keyEncipherment
extendedKeyUsage=serverAuth
subjectAltName=DNS:localhost,DNS:nginx,IP:127.0.0.1
EXT

openssl x509 -req -in /tmp/server.csr \
  -CA /certs/local-ca.crt -CAkey /certs/local-ca.key \
  -CAcreateserial -out /certs/server.crt -days 365 -sha256 \
  -extfile /tmp/server.ext >/dev/null 2>&1

chmod 600 /certs/local-ca.key /certs/server.key
chmod 644 /certs/local-ca.crt /certs/server.crt
rm -f /certs/local-ca.srl

echo "Generated development CA and localhost/nginx HTTPS certificate."
echo "CA: /certs/local-ca.crt (share with local services as TLS_CA_FILE)."
echo "Private keys must NEVER be committed to Git."
