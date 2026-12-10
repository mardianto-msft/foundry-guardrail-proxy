#!/usr/bin/env bash
set -euo pipefail

# Dynamically update APIM Backend Pool (pool-edu-tutor) routing without redeploying
# your application or the Guardrail Container App.
#
# Usage examples:
#   ./scripts/switch_model_routing.sh show                   # Inspect current pool weights/priorities
#   ./scripts/switch_model_routing.sh canary 50 50           # 50% primary (gpt-6-luna) / 50% secondary (gpt-6-sol)
#   ./scripts/switch_model_routing.sh canary 90 10           # 90% primary / 10% secondary (default)
#   ./scripts/switch_model_routing.sh hotswap secondary      # 100% to gpt-6-sol (primary kept as P2 failover)
#   ./scripts/switch_model_routing.sh hotswap primary        # 100% to gpt-6-luna (secondary kept as P2 failover)
#   ./scripts/switch_model_routing.sh failover primary       # Active-passive: P1 primary, P2 secondary on 429/5xx
#   ./scripts/switch_model_routing.sh failover secondary     # Active-passive: P1 secondary, P2 primary on 429/5xx

# Resolve active environment values from azd (or override via env vars)
SUB="${AZURE_SUBSCRIPTION_ID:-$(azd env get-value AZURE_SUBSCRIPTION_ID)}"
RG="${AZURE_RESOURCE_GROUP:-$(azd env get-value AZURE_RESOURCE_GROUP)}"
APIM="${APIM_NAME:-$(azd env get-value APIM_NAME)}"

# Backend names defined in infra/modules/apim.bicep (change these if you add a new backend)
POOL_NAME="${APIM_POOL_NAME:-pool-edu-tutor}"
PRIMARY_BACKEND="${APIM_PRIMARY_BACKEND:-backend-gpt-6-luna}"
SECONDARY_BACKEND="${APIM_SECONDARY_BACKEND:-backend-gpt-6-sol}"

APIM_BASE="/subscriptions/${SUB}/resourceGroups/${RG}/providers/Microsoft.ApiManagement/service/${APIM}"
POOL_URL="https://management.azure.com${APIM_BASE}/backends/${POOL_NAME}?api-version=2024-05-01"

update_pool() {
  local p_prio="$1"
  local p_weight="$2"
  local s_prio="$3"
  local s_weight="$4"

  # APIM requires weights >= 1 for any service included in the pool.
  # To send 100% to one backend while keeping the other as a warm backup,
  # place the active backend at priority 1 and the backup at priority 2.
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

  *)
    echo "Unknown command: $CMD" >&2
    echo "Usage: $0 {show | canary <p_weight> <s_weight> | hotswap primary|secondary | failover primary|secondary}" >&2
    exit 1
    ;;
esac
