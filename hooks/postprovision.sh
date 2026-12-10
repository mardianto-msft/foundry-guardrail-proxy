#!/usr/bin/env bash
set -euo pipefail

# AZD postprovision hook: sync non-secret deployment outputs into local .env
# so local CLI and automated tests target the provisioned environment.

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
ENV_FILE="${ROOT_DIR}/.env"

get_val() {
  azd env get-value "$1" 2>/dev/null || true
}

FOUNDRY_ENDPOINT="$(get_val AZURE_FOUNDRY_ENDPOINT)"
DECISION_DEP="$(get_val AZURE_DECISION_DEPLOYMENT)"
LLM_DEP="$(get_val AZURE_LLM_DEPLOYMENT)"
SUBSCRIPTION_ID="$(get_val AZURE_SUBSCRIPTION_ID)"
RESOURCE_GROUP="$(get_val AZURE_RESOURCE_GROUP)"
FOUNDRY_ACCOUNT="$(get_val AZURE_FOUNDRY_ACCOUNT)"
RAI_POLICY="$(get_val AZURE_RAI_POLICY_NAME)"
GUARDRAIL_API_URL="$(get_val GUARDRAIL_API_URL)"
APIM_GATEWAY_URL="$(get_val APIM_GATEWAY_URL)"
APIM_OPENAI_BASE_URL="$(get_val APIM_OPENAI_BASE_URL)"

cat > "$ENV_FILE" <<EOF
AZURE_FOUNDRY_ENDPOINT=${FOUNDRY_ENDPOINT}
AZURE_DECISION_DEPLOYMENT=${DECISION_DEP:-guardrail-decision-1-1}
AZURE_LLM_DEPLOYMENT=${LLM_DEP:-gpt-6-luna}
AZURE_OPENAI_API_VERSION=2024-10-21
AZURE_SUBSCRIPTION_ID=${SUBSCRIPTION_ID}
AZURE_RESOURCE_GROUP=${RESOURCE_GROUP}
AZURE_FOUNDRY_ACCOUNT=${FOUNDRY_ACCOUNT}
AZURE_RAI_POLICY_NAME=${RAI_POLICY:-custom-guardrail-policy}
GUARDRAIL_API_URL=${GUARDRAIL_API_URL}
APIM_GATEWAY_URL=${APIM_GATEWAY_URL}
APIM_OPENAI_BASE_URL=${APIM_OPENAI_BASE_URL}
GUARDRAIL_DEFAULT_ACTION=annotate
GUARDRAIL_CONFIDENCE_THRESHOLD=0.50
GUARDRAIL_CLASSIFIER_INSTRUCTIONS="Classify the user prompt into the single most accurate guardrail category based on each category's criteria."
EOF

echo "[postprovision] Synced non-secret azd outputs to .env (RG=${RESOURCE_GROUP}, APIM=${APIM_OPENAI_BASE_URL})."
