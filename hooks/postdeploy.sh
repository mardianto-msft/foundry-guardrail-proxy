#!/usr/bin/env bash
set -euo pipefail

# AZD postdeploy hook: verify the deployed Container App serves the real FastAPI
# guardrail JSON health payload (not a bootstrap placeholder page).

GUARDRAIL_API_URL="$(azd env get-value GUARDRAIL_API_URL 2>/dev/null || true)"
EXPECTED_LLM="$(azd env get-value AZURE_LLM_DEPLOYMENT 2>/dev/null || echo "gpt-6-luna")"

if [[ -z "$GUARDRAIL_API_URL" ]]; then
  echo "[postdeploy] ERROR: GUARDRAIL_API_URL is not set in azd environment." >&2
  exit 1
fi

HEALTH_URL="${GUARDRAIL_API_URL%/}/health"
echo "[postdeploy] Verifying JSON health gate at ${HEALTH_URL} (expected llm_deployment=${EXPECTED_LLM})..."

MAX_ATTEMPTS=12
SLEEP_SECONDS=10

for attempt in $(seq 1 "$MAX_ATTEMPTS"); do
  HTTP_CODE=""
  BODY="$(curl -sS -m 15 -w "\n%{http_code}" "$HEALTH_URL" 2>/dev/null || true)"
  HTTP_CODE="$(echo "$BODY" | tail -n1)"
  PAYLOAD="$(echo "$BODY" | sed '$d')"

  if [[ "$HTTP_CODE" == "200" ]]; then
    if python3 - "$PAYLOAD" "$EXPECTED_LLM" <<'PY'
import json, sys
raw, expected_llm = sys.argv[1], sys.argv[2]
data = json.loads(raw)
assert isinstance(data, dict), "Expected JSON object"
assert data.get("status") == "ok", f"Unexpected status: {data.get('status')!r}"
assert data.get("llm_deployment") == expected_llm, (
    f"Expected llm_deployment={expected_llm!r}, got {data.get('llm_deployment')!r}"
)
print(
    f"[postdeploy] Health gate passed: status={data['status']}, "
    f"default_action={data.get('default_action')}, "
    f"decision_deployment={data.get('decision_deployment')}, "
    f"llm_deployment={data.get('llm_deployment')}, "
    f"rai_policy_name={data.get('rai_policy_name')}"
)
PY
    then
      exit 0
    fi
  fi

  echo "[postdeploy] Attempt ${attempt}/${MAX_ATTEMPTS}: HTTP=${HTTP_CODE:-err}, waiting ${SLEEP_SECONDS}s for revision startup..."
  sleep "$SLEEP_SECONDS"
done

echo "[postdeploy] ERROR: Health gate failed after ${MAX_ATTEMPTS} attempts at ${HEALTH_URL}." >&2
exit 1
