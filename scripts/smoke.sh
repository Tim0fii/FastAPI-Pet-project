#!/usr/bin/env bash
# Post-deploy smoke test against an environment's public URL.
#   scripts/smoke.sh http://shop-staging-123.eu-central-1.elb.amazonaws.com
set -euo pipefail
BASE=${1:?base url}
for path in /products "/products?limit=1"; do
  code=$(curl -s -o /dev/null -w '%{http_code}' --retry 10 --retry-delay 6 --retry-all-errors "$BASE$path")
  echo "GET $path -> $code"
  [[ "$code" == "200" ]]
done
code=$(curl -s -o /dev/null -w '%{http_code}' "$BASE/orders")
echo "GET /orders (no token) -> $code"
[[ "$code" == "401" ]]
