#!/usr/bin/env bash
set -euo pipefail

# AZD postdeploy hook: verify the deployed Container App serves the real FastAPI
# guardrail JSON health payload (not a bootstrap placeholder page).

GUARDRAIL_API_URL="$(azd env get-value GUARDRAIL_API_URL 2>/dev/null || true)"
APIM_OPENAI_BASE_URL="$(azd env get-value APIM_OPENAI_BASE_URL 2>/dev/null || true)"

if [[ -z "$GUARDRAIL_API_URL" ]]; then
  echo "[postdeploy] ERROR: GUARDRAIL_API_URL is not set in azd environment." >&2
  exit 1
fi

HEALTH_URL="${GUARDRAIL_API_URL%/}/health"
echo "[postdeploy] Verifying Guardrail Service JSON health gate at ${HEALTH_URL}..."

MAX_ATTEMPTS=12
SLEEP_SECONDS=10

for attempt in $(seq 1 "$MAX_ATTEMPTS"); do
  HTTP_CODE=""
  BODY="$(curl -sS -m 15 -w "\n%{http_code}" "$HEALTH_URL" 2>/dev/null || true)"
  HTTP_CODE="$(echo "$BODY" | tail -n1)"
  PAYLOAD="$(echo "$BODY" | sed '$d')"

  if [[ "$HTTP_CODE" == "200" ]]; then
    if python3 - "$PAYLOAD" <<'PY'
import json, sys
data = json.loads(sys.argv[1])
assert isinstance(data, dict), "Expected JSON object"
assert data.get("status") == "ok", f"Unexpected status: {data.get('status')!r}"
assert data.get("categories_count", 0) >= 2, f"Expected >=2 categories, got {data}"
print(
    f"[postdeploy] Guardrail Service health passed: status={data['status']}, "
    f"default_action={data.get('default_action')}, "
    f"decision_deployment={data.get('decision_deployment')}, "
    f"rai_policy_name={data.get('rai_policy_name')}, "
    f"categories_count={data.get('categories_count')}"
)
PY
    then
      if [[ -n "$APIM_OPENAI_BASE_URL" ]]; then
        echo "[postdeploy] Verifying APIM AI Gateway models endpoint at ${APIM_OPENAI_BASE_URL}/models..."
        MODELS_BODY="$(curl -sS -m 15 "${APIM_OPENAI_BASE_URL}/models" 2>/dev/null || true)"
        python3 - "$MODELS_BODY" <<'PY'
import json, sys
data = json.loads(sys.argv[1])
ids = [m["id"] for m in data.get("data", [])]
assert "edu-tutor" in ids, f"Expected 'edu-tutor' logical model in APIM /models, got {ids}"
print(f"[postdeploy] APIM AI Gateway ready: logical models={ids}")
PY
      fi
      exit 0
    fi
  fi

  echo "[postdeploy] Attempt ${attempt}/${MAX_ATTEMPTS}: HTTP=${HTTP_CODE:-err}, waiting ${SLEEP_SECONDS}s for revision startup..."
  sleep "$SLEEP_SECONDS"
done

echo "[postdeploy] ERROR: Health gate failed after ${MAX_ATTEMPTS} attempts at ${HEALTH_URL}." >&2
exit 1
