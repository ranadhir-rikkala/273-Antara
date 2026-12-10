#!/usr/bin/env sh
set -e
cd "$(dirname "$0")/.."
API="${ANTARA_URL:-http://localhost:8000}"
EVERYONE="employees,contractors,managers,security-leads"
INTERNAL="employees,managers,security-leads"
AUTH_USER="X-User-Id: seed"
AUTH_GROUPS="X-User-Groups: employees,contractors,managers,security-leads,operators,service-desk"
AUTH_TOKEN="Authorization: Bearer ${ANTARA_SERVICE_TOKEN:-}"

audience() {
  case "$1" in
    open-vulnerabilities-embargoed.md | secrets-management.md) echo "security-leads,operators" ;;
    hr-compensation-confidential.md) echo "managers,people-ops,executives" ;;
    reorg-plan-2027-managers-only.md) echo "managers" ;;
    incident-ir-2041-forensics-security-leads-only.md) echo "security-leads" ;;
    service-desk-bridge-pins-service-desk-only.md) echo "service-desk" ;;
    api-rate-limits.md | backup-and-disaster-recovery.md | customer-data-classification.md | infrastructure-and-environments.md | payments-service-architecture.md) echo "$INTERNAL" ;;
    hardware-and-equipment-requests.md | printing.md | vpn-faq.md | wifi.md) echo "employees" ;;
    *) echo "$EVERYONE" ;;
  esac
}

added=0
for file in demo/policies/*.md; do
  name=$(basename "$file")
  if curl -fs -H "$AUTH_USER" -H "$AUTH_GROUPS" -H "$AUTH_TOKEN" "$API/documents?title=$name" | grep -q '"document_id"'; then
    echo "already loaded  $name"
    continue
  fi
  curl -fs -o /dev/null -H "$AUTH_USER" -H "$AUTH_GROUPS" -H "$AUTH_TOKEN" -F "file=@$file" -F "groups=$(audience "$name")" "$API/documents"
  echo "uploaded        $name  ->  $(audience "$name")"
  added=$((added + 1))
done

total=$(ls demo/policies/*.md | wc -l | tr -d ' ')
printf 'waiting for %s documents to be READY' "$total"
for _ in $(seq 1 120); do
  ready=0
  for file in demo/policies/*.md; do
    curl -fs -H "$AUTH_USER" -H "$AUTH_GROUPS" -H "$AUTH_TOKEN" "$API/documents?title=$(basename "$file")" | grep -q '"status": *"READY"' && ready=$((ready + 1))
  done
  [ "$ready" -ge "$total" ] && break
  printf '.'
  sleep 5
done
echo
echo "$added new, $ready of $total demo documents READY"
