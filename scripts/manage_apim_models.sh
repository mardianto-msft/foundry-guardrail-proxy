#!/usr/bin/env bash
set -euo pipefail

# Manage Microsoft Foundry models and APIM Backend Pool (pool-edu-tutor) routing
# dynamically — with zero changes or redeployment of your application or Container App.
#
# Usage examples:
#   ./scripts/manage_apim_models.sh show                                   # Inspect current pool weights/priorities
#   ./scripts/manage_apim_models.sh canary 50 50                           # 50% primary (gpt-6-luna) / 50% secondary (gpt-6-sol)
#   ./scripts/manage_apim_models.sh canary 90 10                           # 90% primary / 10% secondary (default)
#   ./scripts/manage_apim_models.sh hotswap secondary                      # 100% to gpt-6-sol (primary kept as P2 backup)
#   ./scripts/manage_apim_models.sh hotswap primary                        # 100% to gpt-6-luna (secondary kept as P2 backup)
#   ./scripts/manage_apim_models.sh failover primary                       # Active-passive: P1 primary, P2 secondary on 429/5xx
#   ./scripts/manage_apim_models.sh onboard gpt-6.1-sol 10 50              # Auto-pick latest model version, then onboard at 10% weight
#   ./scripts/manage_apim_models.sh onboard gpt-6.1-sol --version 2026-09-29 10 50
#                                                                          # Pin a specific model version explicitly

# -----------------------------------------------------------------------------
# 1. Resolve Azure resource identifiers from the active azd environment
#    (You can override any of these with standard environment variables.)
# -----------------------------------------------------------------------------
SUB="${AZURE_SUBSCRIPTION_ID:-$(azd env get-value AZURE_SUBSCRIPTION_ID)}"
RG="${AZURE_RESOURCE_GROUP:-$(azd env get-value AZURE_RESOURCE_GROUP)}"
APIM="${APIM_NAME:-$(azd env get-value APIM_NAME)}"
FOUNDRY_ACCOUNT="${AZURE_FOUNDRY_ACCOUNT:-$(azd env get-value AZURE_FOUNDRY_ACCOUNT)}"
FOUNDRY_ENDPOINT="${AZURE_FOUNDRY_ENDPOINT:-$(azd env get-value AZURE_FOUNDRY_ENDPOINT)}"
FOUNDRY_ENDPOINT="${FOUNDRY_ENDPOINT%/}"
RAI_POLICY="${AZURE_RAI_POLICY_NAME:-$(azd env get-value AZURE_RAI_POLICY_NAME 2>/dev/null || echo "custom-guardrail-policy")}"

# Backend & pool names defined in infra/modules/apim.bicep
POOL_NAME="${APIM_POOL_NAME:-pool-edu-tutor}"
PRIMARY_BACKEND="${APIM_PRIMARY_BACKEND:-backend-gpt-6-luna}"
SECONDARY_BACKEND="${APIM_SECONDARY_BACKEND:-backend-gpt-6-sol}"

APIM_BASE="/subscriptions/${SUB}/resourceGroups/${RG}/providers/Microsoft.ApiManagement/service/${APIM}"
FOUNDRY_BASE="/subscriptions/${SUB}/resourceGroups/${RG}/providers/Microsoft.CognitiveServices/accounts/${FOUNDRY_ACCOUNT}"
POOL_URL="https://management.azure.com${APIM_BASE}/backends/${POOL_NAME}?api-version=2024-05-01"

# -----------------------------------------------------------------------------
# Helper: Update pool-edu-tutor with two backends (primary & secondary)
# -----------------------------------------------------------------------------
update_pool() {
  local p_prio="$1"
  local p_weight="$2"
  local s_prio="$3"
  local s_weight="$4"

  # APIM requires weight >= 1 for every backend in a pool.
  # - Weighted canary: set both backends to priority=1 with desired weights (e.g. 90/10, 50/50).
  # - 100% hot-swap / active-passive failover: set active backend to priority=1 and backup to priority=2.
  local body
  body=$(cat <<EOF
{
  "properties": {
    "description": "Weighted & circuit-breaker-protected Foundry LLM pool for logical alias edu-tutor",
    "type": "Pool",
    "pool": {
      "services": [
        {
          "id": "${APIM_BASE}/backends/${PRIMARY_BACKEND}",
          "priority": ${p_prio},
          "weight": ${p_weight}
        },
        {
          "id": "${APIM_BASE}/backends/${SECONDARY_BACKEND}",
          "priority": ${s_prio},
          "weight": ${s_weight}
        }
      ]
    }
  }
}
EOF
)

  echo "Updating APIM Backend Pool '${POOL_NAME}' on '${APIM}'..."
  az rest --method PUT --url "$POOL_URL" --body "$body" \
    --query "properties.pool.services[].{backend:id, priority:priority, weight:weight}" -o table
}

# -----------------------------------------------------------------------------
# Helper: Resolve model version for onboarding
# - If a version is supplied (--version or positional), use that value.
# - Otherwise, query the Foundry account for OpenAI models supporting
#   GlobalStandard, preferring isDefaultVersion=true and falling back to the
#   latest version using natural version sorting.
# -----------------------------------------------------------------------------
resolve_model_version() {
  local model_name="$1"
  local requested_version="${2:-}"
  if [[ -n "$requested_version" ]]; then
    echo "$requested_version"
    return 0
  fi

  local models_json
  models_json="$(az cognitiveservices account list-models \
    --subscription "$SUB" \
    --resource-group "$RG" \
    --name "$FOUNDRY_ACCOUNT" \
    --query "[?name=='${model_name}' && format=='OpenAI'].{version:version,isDefaultVersion:isDefaultVersion,skus:skus[].name}" -o json)"

  python3 - "$models_json" <<'PY'
import json
import re
import sys

def version_key(ver: str):
    return [(0, int(p)) if p.isdigit() else (1, p) for p in re.split(r"(\d+)", ver)]

rows = [r for r in json.loads(sys.argv[1]) if r.get("version")]
if not rows:
    raise SystemExit(1)

global_std = [r for r in rows if "GlobalStandard" in (r.get("skus") or [])]
candidates = global_std or rows

defaults = [r["version"] for r in candidates if r.get("isDefaultVersion")]
chosen = sorted(defaults, key=version_key)[-1] if defaults else sorted((r["version"] for r in candidates), key=version_key)[-1]
print(chosen, end="")
PY
}

# -----------------------------------------------------------------------------
# Helper: Onboard a brand-new Microsoft Foundry model into APIM (3-step flow)
# -----------------------------------------------------------------------------
onboard_model() {
  local model_name="$1"
  local model_version="$2"
  local canary_weight="${3:-10}"
  local sku_capacity="${4:-50}"
  local deployment_name="$model_name"
  local backend_name="backend-${deployment_name}"
  local backend_id="${APIM_BASE}/backends/${backend_name}"

  # Step 1: Deploy the model in Microsoft Foundry bound to Layer 3 RAI policy
  # (APIM's Managed Identity already has Cognitive Services User on the Foundry account.)
  echo "=== Step 1/3: Deploying '${model_name}' (v${model_version}) in Foundry '${FOUNDRY_ACCOUNT}' ==="
  az rest --method PUT \
    --url "https://management.azure.com${FOUNDRY_BASE}/deployments/${deployment_name}?api-version=2025-06-01" \
    --body "{
      \"sku\": {\"name\": \"GlobalStandard\", \"capacity\": ${sku_capacity}},
      \"properties\": {
        \"model\": {\"format\": \"OpenAI\", \"name\": \"${model_name}\", \"version\": \"${model_version}\"},
        \"raiPolicyName\": \"${RAI_POLICY}\"
      }
    }" \
    --query "{name:name, model:properties.model.name, raiPolicy:properties.raiPolicyName, state:properties.provisioningState}" -o table

  # Step 2: Register the APIM Backend pointing to the new Foundry deployment URL
  # Includes a circuit breaker that trips after 3 consecutive 429/5xx errors in 1 minute.
  echo "=== Step 2/3: Creating/updating APIM Backend '${backend_name}' with 429/5xx circuit breaker ==="
  az rest --method PUT \
    --url "https://management.azure.com${backend_id}?api-version=2024-05-01" \
    --body "{
      \"properties\": {
        \"description\": \"Foundry LLM deployment (${deployment_name})\",
        \"url\": \"${FOUNDRY_ENDPOINT}/openai/deployments/${deployment_name}\",
        \"protocol\": \"http\",
        \"circuitBreaker\": {
          \"rules\": [
            {
              \"name\": \"foundry-429-5xx-breaker\",
              \"failureCondition\": {
                \"count\": 3,
                \"errorReasons\": [\"Server errors\"],
                \"interval\": \"PT1M\",
                \"statusCodeRanges\": [
                  {\"min\": 429, \"max\": 429},
                  {\"min\": 500, \"max\": 599}
                ]
              },
              \"tripDuration\": \"PT1M\",
              \"acceptRetryAfter\": true
            }
          ]
        }
      }
    }" \
    --query "{name:name, url:properties.url}" -o table

  # Step 3: Add (or update) the new backend in pool-edu-tutor without removing existing members.
  # Note on routing weights: APIM weights are relative across Priority-1 backends (they do NOT
  # need to sum to 100), and existing backends' weights are left unchanged.
  # Traffic share = model_weight / sum(all Priority-1 weights).
  # Example: if existing P1 backends have weights 90 and 10, onboarding with weight=10 yields
  # 90/110 (~81.8%), 10/110 (~9.1%), and 10/110 (~9.1%). Priority-2 backends remain 0% backup.
  echo "=== Step 3/3: Adding '${backend_name}' to APIM Backend Pool '${POOL_NAME}' (priority=1, weight=${canary_weight}) ==="
  local current_pool updated_body
  current_pool="$(az rest --method GET --url "$POOL_URL")"
  updated_body="$(python3 - "$current_pool" "$backend_id" "$canary_weight" <<'PY'
import json, sys
pool = json.loads(sys.argv[1])
new_id = sys.argv[2]
new_weight = int(sys.argv[3])
services = pool.get("properties", {}).get("pool", {}).get("services", [])
updated = False
for svc in services:
    if svc.get("id", "").lower() == new_id.lower():
        svc["priority"] = 1
        svc["weight"] = new_weight
        updated = True
if not updated:
    services.append({"id": new_id, "priority": 1, "weight": new_weight})
print(json.dumps({
    "properties": {
        "description": pool.get("properties", {}).get("description", "Foundry LLM pool"),
        "type": "Pool",
        "pool": {"services": services},
    }
}))
PY
)"

  az rest --method PUT --url "$POOL_URL" --body "$updated_body" \
    --query "properties.pool.services[].{backend:id, priority:priority, weight:weight}" -o table

  echo "Onboarded '${model_name}'! Application callers using model='edu-tutor' can now receive traffic with zero code changes."
}

print_onboard_usage() {
  cat >&2 <<EOF
Usage: $0 onboard <model_name> [canary_weight=10] [sku_capacity=50]
       $0 onboard <model_name> --version <model_version> [canary_weight=10] [sku_capacity=50]
       $0 onboard <model_name> <model_version> [canary_weight=10] [sku_capacity=50]
Examples:
  $0 onboard gpt-6.1-sol 10 50                      # Auto-resolve latest/default version
  $0 onboard gpt-6.1-sol --version 2026-09-29 10 50 # Pin a specific version
EOF
}

parse_onboard_args() {
  local version_flag=""
  local positional=()

  while [[ $# -gt 0 ]]; do
    case "$1" in
      --version)
        if [[ $# -lt 2 || -z "${2:-}" || "$2" == --* ]]; then
          echo "Error: --version requires a value." >&2
          exit 1
        fi
        version_flag="$2"
        shift 2
        ;;
      --version=*)
        version_flag="${1#*=}"
        if [[ -z "$version_flag" ]]; then
          echo "Error: --version requires a value." >&2
          exit 1
        fi
        shift
        ;;
      --help|-h)
        print_onboard_usage
        exit 0
        ;;
      --*)
        echo "Unknown onboard flag: $1" >&2
        exit 1
        ;;
      *)
        positional+=("$1")
        shift
        ;;
    esac
  done

  if [[ ${#positional[@]} -lt 1 ]]; then
    print_onboard_usage
    exit 1
  fi

  local model_name="${positional[0]}"
  local rest=("${positional[@]:1}")
  local requested_version="${version_flag}"
  local canary_weight="10"
  local sku_capacity="50"

  if [[ ${#rest[@]} -gt 0 ]]; then
    if [[ -n "$requested_version" ]]; then
      canary_weight="${rest[0]:-10}"
      sku_capacity="${rest[1]:-50}"
      if [[ ${#rest[@]} -gt 2 ]]; then
        echo "Too many positional arguments for onboard." >&2
        exit 1
      fi
    else
      # Backward compatibility:
      # - If first remaining positional arg is non-numeric, treat it as model_version.
      # - If numeric, treat it as canary_weight.
      if [[ ! "${rest[0]}" =~ ^[0-9]+$ ]]; then
        requested_version="${rest[0]}"
        canary_weight="${rest[1]:-10}"
        sku_capacity="${rest[2]:-50}"
        if [[ ${#rest[@]} -gt 3 ]]; then
          echo "Too many positional arguments for onboard." >&2
          exit 1
        fi
      else
        canary_weight="${rest[0]:-10}"
        sku_capacity="${rest[1]:-50}"
        if [[ ${#rest[@]} -gt 2 ]]; then
          echo "Too many positional arguments for onboard." >&2
          exit 1
        fi
      fi
    fi
  fi

  if [[ ! "$canary_weight" =~ ^[1-9][0-9]*$ ]]; then
    echo "Error: canary_weight must be a positive integer (got '${canary_weight}')." >&2
    exit 1
  fi
  if [[ ! "$sku_capacity" =~ ^[1-9][0-9]*$ ]]; then
    echo "Error: sku_capacity must be a positive integer (got '${sku_capacity}')." >&2
    exit 1
  fi

  local model_version
  model_version="$(resolve_model_version "$model_name" "$requested_version")" || {
    echo "Unable to resolve a model version for '${model_name}' from Foundry account '${FOUNDRY_ACCOUNT}'." >&2
    echo "Pass --version <model_version> explicitly, or verify the model name exists in this account/region." >&2
    exit 1
  }

  if [[ -n "${requested_version}" ]]; then
    echo "Using user-specified version '${model_version}' for model '${model_name}'."
  else
    echo "Auto-resolved latest/default version '${model_version}' for model '${model_name}'."
  fi

  onboard_model "$model_name" "$model_version" "$canary_weight" "$sku_capacity"
}

CMD="${1:-show}"
case "$CMD" in
  show)
    az rest --method GET --url "$POOL_URL" \
      --query "properties.pool.services[].{backend:id, priority:priority, weight:weight}" -o table
    ;;

  canary)
    # Option 1: Weighted Canary / A-B Rollout (both at Priority 1 with custom weights)
    P_WEIGHT="${2:-50}"
    S_WEIGHT="${3:-50}"
    update_pool 1 "$P_WEIGHT" 1 "$S_WEIGHT"
    ;;

  hotswap)
    # Option 2: Instant 100% Hot-Swap (selected backend at Priority 1, other at Priority 2 backup)
    TARGET="${2:-secondary}"
    if [[ "$TARGET" == "secondary" ]]; then
      update_pool 2 100 1 100
    elif [[ "$TARGET" == "primary" ]]; then
      update_pool 1 100 2 100
    else
      echo "Usage: $0 hotswap primary|secondary" >&2
      exit 1
    fi
    ;;

  failover)
    # Option 3: Active-Passive Priority Failover (trips to P2 automatically on 429/5xx circuit breaker)
    ACTIVE="${2:-primary}"
    if [[ "$ACTIVE" == "primary" ]]; then
      update_pool 1 100 2 100
    elif [[ "$ACTIVE" == "secondary" ]]; then
      update_pool 2 100 1 100
    else
      echo "Usage: $0 failover primary|secondary" >&2
      exit 1
    fi
    ;;

  onboard)
    # Option 4: Onboard a brand-new Foundry model deployment + APIM backend + add to pool
    parse_onboard_args "${@:2}"
    ;;

  *)
    echo "Unknown command: $CMD" >&2
    echo "Usage: $0 {show | canary <p_weight> <s_weight> | hotswap primary|secondary | failover primary|secondary | onboard <model> [version|--version <version>] [weight] [capacity]}" >&2
    exit 1
    ;;
esac
