"""FastAPI HTTP microservice for the Microsoft Foundry hybrid guardrail layer.

In the APIM AI Gateway architecture, Azure API Management owns the OpenAI-compatible
chat completions endpoint, model aliasing, Backend Pools, and failover, and invokes
this microservice's /v1/guardrails/evaluate endpoint in its <inbound> policy.
"""

from __future__ import annotations

from contextlib import asynccontextmanager
import logging
from typing import Literal

from dotenv import load_dotenv
from fastapi import FastAPI, Header, HTTPException

from .config import GuardrailConfig
from .decision_classifier import DecisionAPIError
from .engine import GuardrailEngine
from .models import BatchEvaluateRequest, EvaluateRequest, GuardrailResult, ModeUpdateRequest

load_dotenv()
logger = logging.getLogger("foundry_guardrails.api")

_engine: GuardrailEngine | None = None


def get_engine() -> GuardrailEngine:
    global _engine
    if _engine is None:
        _engine = GuardrailEngine(config=GuardrailConfig.from_env())
    return _engine


@asynccontextmanager
async def lifespan(_app: FastAPI):
    engine = get_engine()
    try:
        engine.warmup()
        logger.info("Guardrail classifier Entra ID token warmed up at startup.")
    except Exception as exc:
        logger.warning(
            "Guardrail startup token warm-up failed (will retry on first request): %s",
            exc,
        )
    yield
    if _engine is not None:
        _engine.close()


app = FastAPI(
    title="Microsoft Foundry Guardrail Evaluation Service",
    version="0.2.0",
    description=(
        "Guardrail evaluation microservice (Layer 1 deterministic pre-filter + Layer 2 "
        "Microsoft-Decision-1.1 classifier) designed to be invoked by Azure API Management "
        "AI Gateway in front of Microsoft Foundry model deployments."
    ),
    lifespan=lifespan,
)


@app.get("/health")
def health() -> dict[str, object]:
    engine = get_engine()
    return {
        "status": "ok",
        "default_action": engine.config.default_action.value,
        "decision_deployment": engine.config.decision_deployment,
        "rai_policy_name": engine.config.rai_policy_name,
        "categories_count": len(engine.catalog.all_categories),
    }


@app.get("/v1/guardrails/config")
def get_config() -> dict[str, object]:
    engine = get_engine()
    effective_actions: dict[str, str] = {
        **engine.catalog.category_actions,
        **{cat: "allow" for cat in engine.catalog.allowed_categories},
        **{k: v.value for k, v in engine.config.category_actions.items()},
    }
    return {
        "default_action": engine.config.default_action.value,
        "category_actions": effective_actions,
        "confidence_threshold": engine.config.confidence_threshold,
        "categories": list(engine.catalog.all_categories),
        "allowed_categories": sorted(engine.catalog.allowed_categories),
        "rai_policy_name": engine.config.rai_policy_name,
    }


@app.patch("/v1/guardrails/config")
def update_config(request: ModeUpdateRequest) -> dict[str, object]:
    engine = get_engine()
    return engine.set_mode(
        default_action=request.default_action,
        category_actions=request.category_actions,
        sync_foundry_rai_policy=request.sync_foundry_rai_policy,
    )


@app.post("/v1/guardrails/evaluate", response_model=GuardrailResult)
def evaluate_prompt(
    request: EvaluateRequest,
    x_guardrail_mode: str | None = Header(default=None),
) -> GuardrailResult:
    engine = get_engine()
    header_mode = x_guardrail_mode.strip().lower() if x_guardrail_mode else None
    if header_mode and header_mode not in ("annotate", "block"):
        raise HTTPException(
            status_code=422,
            detail="X-Guardrail-Mode must be 'annotate' or 'block'.",
        )
    effective_override: Literal["annotate", "block"] | None = (
        request.mode_override or header_mode  # type: ignore[assignment]
    )
    prompt_text = request.extract_prompt()
    try:
        result = engine.evaluate(prompt_text, mode_override=effective_override)
        logger.info(
            "guardrail_eval category=%s action=%s blocked=%s confidence=%.4f latency_ms=%.2f",
            result.category,
            result.action,
            result.blocked,
            result.confidence,
            result.latency_ms,
        )
        return result
    except DecisionAPIError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc


@app.post("/v1/guardrails/evaluate/batch", response_model=list[GuardrailResult])
def evaluate_batch(request: BatchEvaluateRequest) -> list[GuardrailResult]:
    engine = get_engine()
    try:
        return [
            engine.evaluate(prompt, mode_override=request.mode_override)
            for prompt in request.prompts
        ]
    except DecisionAPIError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc
