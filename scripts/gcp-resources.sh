#!/usr/bin/env bash
# Creates the low-cost Google Cloud resources that Antara grants access to, one cloud identity per demo persona,
# and the grantor account the tools pods use. Idempotent. Usage: scripts/gcp-resources.sh up|status|down
set -euo pipefail
cd "$(dirname "$0")/.."
PROJECT="${PROJECT:-antara-273-gke}"
REGION="${REGION:-us-central1}"
ZONE="${ZONE:-us-central1-a}"
export KUBECONFIG="${KUBECONFIG:-$PWD/deploy/gke/.kubeconfig}"
PERSONAS="maya uma dave priya tom sam kim ravi carol jun alice erin omar leo bob li noah zoe fiona grace frank owen nina helen ivan sofia mike rita paul quinn"
GRANTOR="antara-grantor@$PROJECT.iam.gserviceaccount.com"
ROLE_ID="antaraAccessGrantor"
ROLE="projects/$PROJECT/roles/$ROLE_ID"
ROLE_PERMISSIONS="storage.buckets.get,storage.buckets.getIamPolicy,storage.buckets.setIamPolicy,bigquery.datasets.get,bigquery.datasets.update,pubsub.topics.get,pubsub.topics.getIamPolicy,pubsub.topics.setIamPolicy,compute.instances.get,compute.instances.getIamPolicy,compute.instances.setIamPolicy"
FINANCE_BUCKET="gs://$PROJECT-finance-reports"
ENG_BUCKET="gs://$PROJECT-eng-artifacts"
VM="build-runner-01"
BASTION="bastion-01"
TOPIC="payments-events"
LABELS="app=antara-demo"

say() { printf '%s\n' "$*"; }
exists() { "$@" >/dev/null 2>&1; }

service_account() {
  local name="$1" title="$2" attempt
  for attempt in 1 2 3 4 5 6; do
    exists gcloud iam service-accounts describe "$name@$PROJECT.iam.gserviceaccount.com" --project "$PROJECT" && return
    exists gcloud iam service-accounts create "$name" --project "$PROJECT" --display-name "$title" --quiet && return
    sleep 30
  done
  return 1
}

bucket() {
  local url="$1" sample="$2" body="$3"
  exists gcloud storage buckets describe "$url" --project "$PROJECT" ||
    gcloud storage buckets create "$url" --project "$PROJECT" --location "$REGION" --uniform-bucket-level-access \
      --public-access-prevention --default-storage-class STANDARD --quiet >/dev/null
  gcloud storage buckets update "$url" --update-labels "$LABELS" --quiet >/dev/null
  printf '%s\n' "$body" | gcloud storage cp - "$url/$sample" --quiet >/dev/null
  gcloud storage buckets add-iam-policy-binding "$url" --member "serviceAccount:$GRANTOR" --role "$ROLE" \
    --quiet >/dev/null
  gcloud storage buckets remove-iam-policy-binding "$url" --member "serviceAccount:$GRANTOR" \
    --role roles/storage.admin --quiet >/dev/null 2>&1 || true
}

grantor_role() {
  if exists gcloud iam roles describe "$ROLE_ID" --project "$PROJECT"; then
    gcloud iam roles update "$ROLE_ID" --project "$PROJECT" --permissions "$ROLE_PERMISSIONS" --stage GA --quiet >/dev/null
  else
    gcloud iam roles create "$ROLE_ID" --project "$PROJECT" --title "Antara access grantor" \
      --description "Read and change IAM policies on the resources Antara grants, nothing else" \
      --permissions "$ROLE_PERMISSIONS" --stage GA --quiet >/dev/null
  fi
}

dataset() {
  local name="$1" table="$2" select="$3"
  exists bq --project_id "$PROJECT" show "$PROJECT:$name" ||
    bq --project_id "$PROJECT" --location "$REGION" mk --dataset --label "app:antara-demo" "$PROJECT:$name" >/dev/null
  bq --project_id "$PROJECT" --location "$REGION" query --nouse_legacy_sql --quiet \
    "CREATE TABLE IF NOT EXISTS \`$PROJECT.$name.$table\` AS $select" >/dev/null
  local spec
  spec="$(mktemp)"
  bq --project_id "$PROJECT" show --format=json "$PROJECT:$name" 2>/dev/null |
    python3 -c "import json,sys; d=json.load(sys.stdin); e={'role':'$ROLE','userByEmail':'$GRANTOR'};
a=[x for x in d.setdefault('access',[]) if x.get('userByEmail')!='$GRANTOR']+[e]; json.dump({'access':a},sys.stdout)" >"$spec"
  bq --project_id "$PROJECT" update --source "$spec" "$PROJECT:$name" >/dev/null 2>&1
  rm -f "$spec"
}

instance() {
  local name="$1"
  exists gcloud compute instances describe "$name" --zone "$ZONE" --project "$PROJECT" ||
    gcloud compute instances create "$name" --project "$PROJECT" --zone "$ZONE" --machine-type e2-micro --no-address \
      --image-family debian-12 --image-project debian-cloud --boot-disk-size 10GB --boot-disk-type pd-standard \
      --no-service-account --no-scopes --shielded-secure-boot --metadata enable-oslogin=TRUE --labels "$LABELS" \
      --quiet >/dev/null
  gcloud compute instances add-iam-policy-binding "$name" --zone "$ZONE" --project "$PROJECT" \
    --member "serviceAccount:$GRANTOR" --role "$ROLE" --quiet >/dev/null
  gcloud compute instances remove-iam-policy-binding "$name" --zone "$ZONE" --project "$PROJECT" \
    --member "serviceAccount:$GRANTOR" --role roles/compute.instanceAdmin.v1 --quiet >/dev/null 2>&1 || true
}

up() {
  gcloud services enable pubsub.googleapis.com bigquery.googleapis.com storage.googleapis.com compute.googleapis.com \
    iam.googleapis.com iamcredentials.googleapis.com oslogin.googleapis.com --project "$PROJECT" --quiet
  service_account antara-grantor "Antara access grantor"
  grantor_role
  for persona in $PERSONAS; do
    service_account "persona-$persona" "Northwind Ledger: $persona"
    gcloud iam service-accounts add-iam-policy-binding "persona-$persona@$PROJECT.iam.gserviceaccount.com" \
      --project "$PROJECT" --member "serviceAccount:$GRANTOR" --role roles/iam.serviceAccountTokenCreator \
      --quiet >/dev/null
  done
  say "identities: grantor + $(echo $PERSONAS | wc -w | tr -d ' ') personas"

  bucket "$FINANCE_BUCKET" q3-close.csv "$(printf 'account,amount_usd\nrevenue,412000\npayroll,-188000\ncloud,-21400')"
  bucket "$ENG_BUCKET" build-manifest.json '{"service":"antara-app","build":"demo","signed":true}'
  say "buckets: $FINANCE_BUCKET $ENG_BUCKET"

  dataset finance_ledger transactions \
    "SELECT * FROM UNNEST([STRUCT(DATE '2026-11-03' AS day, 'ACME Corp' AS counterparty, 125000.0 AS amount_usd),
      STRUCT(DATE '2026-11-09', 'Payroll run', -94000.0), STRUCT(DATE '2026-11-21', 'Cloud bill', -21400.0)])"
  dataset analytics_sandbox daily_signups \
    "SELECT day, 40 + MOD(EXTRACT(DAYOFYEAR FROM day) * 7, 23) AS signups
      FROM UNNEST(GENERATE_DATE_ARRAY(DATE '2026-11-01', DATE '2026-11-30')) AS day"
  dataset prod_db customers \
    "SELECT * FROM UNNEST([STRUCT('C-1001' AS customer_id, 'enterprise' AS plan, 'us-west' AS region, 48000.0 AS arr_usd),
      STRUCT('C-1002', 'team', 'eu-central', 9600.0), STRUCT('C-1003', 'starter', 'us-east', 1200.0)])"
  dataset payroll_db salaries \
    "SELECT * FROM UNNEST([STRUCT('frank' AS employee, 'Finance' AS department, 98000.0 AS annual_usd),
      STRUCT('alice', 'Engineering', 142000.0), STRUCT('mike', 'Sales', 87000.0)])"
  say "datasets: finance_ledger analytics_sandbox prod_db payroll_db"

  exists gcloud pubsub topics describe "$TOPIC" --project "$PROJECT" ||
    gcloud pubsub topics create "$TOPIC" --project "$PROJECT" --labels "$LABELS" --quiet >/dev/null
  gcloud pubsub topics add-iam-policy-binding "$TOPIC" --project "$PROJECT" --member "serviceAccount:$GRANTOR" \
    --role "$ROLE" --quiet >/dev/null
  gcloud pubsub topics remove-iam-policy-binding "$TOPIC" --project "$PROJECT" --member "serviceAccount:$GRANTOR" \
    --role roles/pubsub.admin --quiet >/dev/null 2>&1 || true
  say "topic: $TOPIC"

  instance "$VM"
  say "vm: $VM (e2-micro, no public IP, OS Login)"
  instance "$BASTION"
  local state
  state="$(gcloud compute instances describe "$BASTION" --zone "$ZONE" --project "$PROJECT" --format 'value(status)')"
  [ "$state" = TERMINATED ] || gcloud compute instances stop "$BASTION" --zone "$ZONE" --project "$PROJECT" --quiet >/dev/null
  say "vm: $BASTION (e2-micro, stopped: only its 10 GB disk is billed)"

  if ! exists kubectl -n antara get secret antara-grantor; then
    local key
    key="$(mktemp)"
    gcloud iam service-accounts keys create "$key" --iam-account "$GRANTOR" --project "$PROJECT" --quiet >/dev/null 2>&1
    kubectl -n antara create secret generic antara-grantor --from-file=key.json="$key" >/dev/null
    rm -f "$key"
  fi
  say "grantor key: Kubernetes secret antara/antara-grantor"
}

status() {
  gcloud iam service-accounts list --project "$PROJECT" --filter "email:persona- OR email:antara-grantor" --format 'value(email)'
  gcloud storage buckets list --project "$PROJECT" --filter "labels.app=antara-demo" --format 'value(name)'
  bq --project_id "$PROJECT" ls --datasets --filter "labels.app:antara-demo" 2>/dev/null | tail -n +3
  gcloud pubsub topics list --project "$PROJECT" --filter "labels.app=antara-demo" --format 'value(name)'
  gcloud compute instances list --project "$PROJECT" --filter "labels.app=antara-demo" --format 'value(name,status)'
}

down() {
  kubectl -n antara delete secret antara-grantor --ignore-not-found >/dev/null
  for name in "$VM" "$BASTION"; do
    gcloud compute instances delete "$name" --zone "$ZONE" --project "$PROJECT" --quiet 2>/dev/null || true
  done
  gcloud pubsub topics delete "$TOPIC" --project "$PROJECT" --quiet 2>/dev/null || true
  for name in finance_ledger analytics_sandbox prod_db payroll_db; do bq --project_id "$PROJECT" rm -r -f -d "$PROJECT:$name" 2>/dev/null || true; done
  for url in "$FINANCE_BUCKET" "$ENG_BUCKET"; do gcloud storage rm -r "$url" --quiet 2>/dev/null || true; done
  for persona in $PERSONAS; do
    gcloud iam service-accounts delete "persona-$persona@$PROJECT.iam.gserviceaccount.com" --project "$PROJECT" \
      --quiet 2>/dev/null || true
  done
  gcloud iam service-accounts delete "$GRANTOR" --project "$PROJECT" --quiet 2>/dev/null || true
  say "removed"
}

case "${1:-}" in
  up) up ;;
  status) status ;;
  down) down ;;
  *) echo "usage: scripts/gcp-resources.sh up|status|down" >&2; exit 2 ;;
esac
