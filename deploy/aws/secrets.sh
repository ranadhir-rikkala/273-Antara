#!/usr/bin/env bash
set -euo pipefail
source "$(dirname "$0")/env.sh"
LOGIN_ENV="$AWS_DIR/overlay/login.env"
if [ -f "$LOGIN_ENV" ]; then
  echo "Logins already exist in $LOGIN_ENV; delete it to make new ones"
  exit 0
fi
password="${DEMO_PASSWORD:-$(python3 -c 'import secrets; print(secrets.token_urlsafe(9))')}"
DEMO_PASSWORD="$password" PYTHONPATH="$AWS_DIR/../.." python3 - "$LOGIN_ENV" <<'PY'
import json
import os
import secrets
import sys

from common.passwords import hash_password

users = {
    "alice": ["employees"],
    "bob": ["contractors"],
    "carol": ["employees", "managers"],
    "dave": ["employees", "security-leads"],
    "erin": ["employees", "operators"],
    "sam": ["employees", "service-desk"],
}
password = os.environ["DEMO_PASSWORD"]
accounts = {name: {"groups": groups, "password": hash_password(password)} for name, groups in users.items()}
with open(sys.argv[1], "w") as env:
    env.write(f"SESSION_SECRET={secrets.token_urlsafe(32)}\n")
    env.write(f"SERVICE_TOKEN={secrets.token_urlsafe(32)}\n")
    env.write(f"LOGIN_USERS={json.dumps(accounts, separators=(',', ':'))}\n")
PY
chmod 600 "$LOGIN_ENV"
printf '%s\n' "$password" > "$AWS_DIR/.demo-password"
chmod 600 "$AWS_DIR/.demo-password"
echo "Demo password for alice, bob, carol, dave, erin and sam: $password"
