#!/usr/bin/env sh
# Create a self-signed HTTPS certificate for testing on the local network,
# e.g. so phone browsers allow camera/GPS for selfie attendance.
#   Usage: sh scripts/make_lan_cert.sh 192.168.0.188
# Not for production: use docker-compose.tls.yml with a real domain there.
set -e
IP="${1:?Usage: make_lan_cert.sh <LAN-IP>}"
DIR="$(dirname "$0")/../nginx/lan-certs"
mkdir -p "$DIR"
MSYS_NO_PATHCONV=1 openssl req -x509 -newkey rsa:2048 -nodes -days 397 \
  -keyout "$DIR/lan.key" -out "$DIR/lan.crt" \
  -subj "/CN=WorkSphere LAN ($IP)" \
  -addext "subjectAltName=IP:$IP,DNS:localhost,IP:127.0.0.1" \
  -addext "basicConstraints=critical,CA:FALSE" \
  -addext "keyUsage=critical,digitalSignature,keyEncipherment" \
  -addext "extendedKeyUsage=serverAuth"
echo "Created $DIR/lan.crt and lan.key for $IP"
