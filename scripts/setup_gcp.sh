#!/usr/bin/env bash
# =============================================================================
# setup_gcp.sh  —  one-time GCP resource bootstrap for shipment-ai
#
# Idempotent: safe to re-run if a step was already completed.
# Run once from your local machine (or Cloud Shell) before the first deploy.
#
# Prerequisites:
#   - gcloud CLI authenticated: gcloud auth login
#   - Set GITHUB_ORG and GITHUB_REPO below (or via env vars)
# =============================================================================
set -euo pipefail

# ── Configure these ──────────────────────────────────────────────────────────
PROJECT_ID="${GCP_PROJECT_ID:-gen-lang-client-0248791291}"
REGION="us-central1"
SERVICE="shipment-ai"
AR_REPO="shipment-ai"

# Your GitHub org/username and repo name  (e.g. "myuser/shipment-ai")
GITHUB_ORG="${GITHUB_ORG:-myuser}"
GITHUB_REPO="${GITHUB_REPO:-shipment-ai}"

# Service account that GitHub Actions will impersonate
SA_NAME="github-actions-deploy"
SA_EMAIL="${SA_NAME}@${PROJECT_ID}.iam.gserviceaccount.com"

# Workload Identity pool & provider names
WI_POOL="github-pool"
WI_PROVIDER="github-provider"
# ── End config ───────────────────────────────────────────────────────────────

GREEN='\033[0;32m'; YELLOW='\033[1;33m'; NC='\033[0m'
step() { echo -e "${GREEN}==> $*${NC}"; }
warn() { echo -e "${YELLOW}WARN: $*${NC}"; }

step "Project: $PROJECT_ID"
gcloud config set project "$PROJECT_ID"

# ── 1. Enable required APIs ───────────────────────────────────────────────────
step "Enabling APIs..."
gcloud services enable \
  run.googleapis.com \
  artifactregistry.googleapis.com \
  cloudbuild.googleapis.com \
  secretmanager.googleapis.com \
  iam.googleapis.com \
  iamcredentials.googleapis.com \
  --project "$PROJECT_ID"

# ── 2. Create Artifact Registry repository ────────────────────────────────────
step "Creating Artifact Registry repo: $AR_REPO..."
if ! gcloud artifacts repositories describe "$AR_REPO" \
    --location="$REGION" --project="$PROJECT_ID" &>/dev/null; then
  gcloud artifacts repositories create "$AR_REPO" \
    --repository-format=docker \
    --location="$REGION" \
    --description="Docker images for $SERVICE" \
    --project="$PROJECT_ID"
else
  warn "Artifact Registry repo $AR_REPO already exists, skipping."
fi

# ── 3. Create Service Account for GitHub Actions ──────────────────────────────
step "Creating service account: $SA_NAME..."
if ! gcloud iam service-accounts describe "$SA_EMAIL" \
    --project="$PROJECT_ID" &>/dev/null; then
  gcloud iam service-accounts create "$SA_NAME" \
    --display-name="GitHub Actions — Cloud Run deploy" \
    --project="$PROJECT_ID"
else
  warn "Service account $SA_EMAIL already exists, skipping."
fi

# Wait for SA to fully propagate before IAM bindings
step "Waiting for service account to propagate..."
for i in $(seq 1 12); do
  gcloud iam service-accounts describe "$SA_EMAIL" --project="$PROJECT_ID" &>/dev/null && break
  echo "  attempt $i/12 — waiting 5s..."
  sleep 5
done

# ── 4. Grant IAM roles to the service account ─────────────────────────────────
step "Granting IAM roles..."
for ROLE in \
  roles/run.admin \
  roles/artifactregistry.writer \
  roles/iam.serviceAccountUser \
  roles/secretmanager.secretAccessor; do
  gcloud projects add-iam-policy-binding "$PROJECT_ID" \
    --member="serviceAccount:$SA_EMAIL" \
    --role="$ROLE" \
    --condition=None \
    --quiet
done

# ── 5. Workload Identity Federation (no long-lived key needed) ────────────────
step "Creating Workload Identity pool: $WI_POOL..."
if ! gcloud iam workload-identity-pools describe "$WI_POOL" \
    --location=global --project="$PROJECT_ID" &>/dev/null; then
  gcloud iam workload-identity-pools create "$WI_POOL" \
    --location=global \
    --display-name="GitHub Actions pool" \
    --project="$PROJECT_ID"
else
  warn "WI pool $WI_POOL already exists, skipping."
fi

POOL_ID=$(gcloud iam workload-identity-pools describe "$WI_POOL" \
  --location=global \
  --project="$PROJECT_ID" \
  --format='value(name)')

step "Creating Workload Identity provider: $WI_PROVIDER..."
if ! gcloud iam workload-identity-pools providers describe "$WI_PROVIDER" \
    --location=global \
    --workload-identity-pool="$WI_POOL" \
    --project="$PROJECT_ID" &>/dev/null; then
  gcloud iam workload-identity-pools providers create-oidc "$WI_PROVIDER" \
    --location=global \
    --workload-identity-pool="$WI_POOL" \
    --display-name="GitHub OIDC provider" \
    --issuer-uri="https://token.actions.githubusercontent.com" \
    --attribute-mapping="google.subject=assertion.sub,attribute.repository=assertion.repository,attribute.actor=assertion.actor,attribute.ref=assertion.ref" \
    --attribute-condition="assertion.repository=='${GITHUB_ORG}/${GITHUB_REPO}'" \
    --project="$PROJECT_ID"
else
  warn "WI provider $WI_PROVIDER already exists, skipping."
fi

step "Binding WI provider to service account..."
gcloud iam service-accounts add-iam-policy-binding "$SA_EMAIL" \
  --project="$PROJECT_ID" \
  --role="roles/iam.workloadIdentityUser" \
  --member="principalSet://iam.googleapis.com/${POOL_ID}/attribute.repository/${GITHUB_ORG}/${GITHUB_REPO}"

WI_PROVIDER_FULL="${POOL_ID}/providers/${WI_PROVIDER}"

# ── 6. Store GROQ_API_KEY in Secret Manager ───────────────────────────────────
step "Creating Secret Manager secret: groq-api-key..."
if ! gcloud secrets describe "groq-api-key" --project="$PROJECT_ID" &>/dev/null; then
  read -rsp "Enter your GROQ_API_KEY: " GROQ_KEY
  echo
  echo -n "$GROQ_KEY" \
    | gcloud secrets create "groq-api-key" \
        --data-file=- \
        --project="$PROJECT_ID"
  unset GROQ_KEY
else
  warn "Secret groq-api-key already exists, skipping."
fi

# ── 7. Allow Cloud Run identity to access the secret ─────────────────────────
PROJECT_NUMBER=$(gcloud projects describe "$PROJECT_ID" --format='value(projectNumber)')
COMPUTE_SA="${PROJECT_NUMBER}-compute@developer.gserviceaccount.com"
step "Granting secret access to Cloud Run identity..."
gcloud secrets add-iam-policy-binding "groq-api-key" \
  --project="$PROJECT_ID" \
  --member="serviceAccount:${COMPUTE_SA}" \
  --role="roles/secretmanager.secretAccessor" \
  --quiet

# ── 8. Print GitHub Actions variable values ───────────────────────────────────
echo ""
echo "============================================================"
echo " All GCP resources provisioned."
echo " Add these as GitHub Actions VARIABLES in:"
echo " Settings → Secrets and variables → Actions → Variables"
echo "============================================================"
echo ""
echo "  GCP_PROJECT_ID                 = $PROJECT_ID"
echo "  GCP_WORKLOAD_IDENTITY_PROVIDER = $WI_PROVIDER_FULL"
echo "  GCP_SERVICE_ACCOUNT            = $SA_EMAIL"
echo ""
echo "No GitHub secrets needed — Workload Identity = keyless auth."
echo "============================================================"
