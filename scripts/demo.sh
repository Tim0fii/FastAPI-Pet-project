#!/usr/bin/env bash
# Walk through the order saga against the local stack (make up) and print each step.
set -euo pipefail
G=${GATEWAY:-http://localhost:8080}
ADMIN=${ADMIN_EMAIL:-admin@example.com}
PASS=demo-password-123
ADMIN_PASS=${ADMIN_PASSWORD:-admin-password-123}  # same default as tests/e2e
c() { curl -sS -H 'content-type: application/json' "$@"; }
step() { printf '\n\033[1;36m▶ %s\033[0m\n' "$*"; }
jqp() { python3 -c "import sys,json; d=json.load(sys.stdin); print($1)"; }

step "Register + log in as admin ($ADMIN) and a customer"
c -X POST "$G/auth/register" -d "{\"email\":\"$ADMIN\",\"password\":\"$ADMIN_PASS\",\"full_name\":\"Admin\"}" >/dev/null || true
ADMIN_TOKEN=$(c -X POST "$G/auth/login" -d "{\"email\":\"$ADMIN\",\"password\":\"$ADMIN_PASS\"}" | jqp 'd["access_token"]')
EMAIL="demo-$RANDOM@example.com"
c -X POST "$G/auth/register" -d "{\"email\":\"$EMAIL\",\"password\":\"$PASS\",\"full_name\":\"Demo Customer\"}" | jqp '"customer id: " + d["id"]'
TOKEN=$(c -X POST "$G/auth/login" -d "{\"email\":\"$EMAIL\",\"password\":\"$PASS\"}" | jqp 'd["access_token"]')

step "Admin creates a product with stock=2"
PRODUCT=$(c -X POST "$G/products" -H "authorization: Bearer $ADMIN_TOKEN" \
  -d "{\"sku\":\"DEMO-$RANDOM\",\"name\":\"Mechanical keyboard\",\"price\":\"129.90\",\"stock\":2}" | jqp 'd["id"]')
echo "product id: $PRODUCT"

order() {
  c -X POST "$G/orders" -H "authorization: Bearer $TOKEN" \
    -d "{\"items\":[{\"product_id\":\"$PRODUCT\",\"quantity\":$1}]}" | jqp 'd["id"] + " status=" + d["status"]'
}
wait_final() {
  for _ in $(seq 1 30); do
    s=$(c "$G/orders/$1" -H "authorization: Bearer $TOKEN" | jqp 'd["status"] + ((" (" + d["status_reason"] + ")") if d["status_reason"] else "")')
    [[ "$s" != PENDING* ]] && { echo "order $1 -> $s"; return; }
    sleep 0.5
  done
  echo "order $1 still PENDING"
}

step "Customer orders 1 keyboard (enough stock)"
O1=$(order 1); echo "$O1"; wait_final "${O1%% *}"

step "Customer orders 5 keyboards (not enough stock)"
O2=$(order 5); echo "$O2"; wait_final "${O2%% *}"

step "Notifications received by the customer"
sleep 1
c "$G/notifications" -H "authorization: Bearer $TOKEN" | jqp '"\n".join("  ✉  " + n["subject"] + "  (" + n["channel"] + ", " + n["status"] + ")" for n in d["items"])'

step "Remaining stock"
c "$G/products/$PRODUCT" | jqp '"stock=" + str(d["stock"])'
echo -e "\nTraces: http://localhost:16686 (service: orders)"
