"""FastAPI HTTP wrapper for the Microsoft Foundry hybrid guardrail layer."""

from __future__ import annotations

from contextlib import asynccontextmanager
import logging
from typing import Any, Literal

from dotenv import load_dotenv
from fastapi import FastAPI, Header, HTTPException, Request
from fastapi.responses import JSONResponse, Response, StreamingResponse

from .config import GuardrailConfig
from .decision_classifier import DecisionAPIError
from .engine import GuardrailEngine
from .models import BatchEvaluateRequest, EvaluateRequest, GuardrailResult, ModeUpdateRequest
from .proxy import (
    FoundryLLMProxy,
    build_guardrail_headers,
    build_openai_block_payload,
    extract_prompt_from_messages,
)

load_dotenv()
logger = logging.getLogger("foundry_guardrails.api")

_engine: GuardrailEngine | None = None
_proxy: FoundryLLMProxy | None = None


def get_engine() -> GuardrailEngine:
    global _engine
    if _engine is None:
        _engine = GuardrailEngine(config=GuardrailConfig.from_env())
    return _engine


def get_proxy() -> FoundryLLMProxy:
    global _proxy
    if _proxy is None:
        _proxy = FoundryLLMProxy(config=get_engine().config)
    return _proxy


@asynccontextmanager
async def lifespan(_app: FastAPI):
    get_engine()
    get_proxy()
    yield
    if _proxy is not None:
        await _proxy.aclose()
    if _engine is not None:
        _engine.close()


app = FastAPI(
    title="Microsoft Foundry Education Guardrail Service",
    version="0.1.0",
    description=(
        "Hybrid guardrail API combining a deterministic input pre-filter, Microsoft Foundry "
        "custom RAI policies, and Microsoft-Decision-1.1 classification with annotate-first "
        "and switchable block enforcement."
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
        "llm_deployment": engine.config.llm_deployment,
        "rai_policy_name": engine.config.rai_policy_name,
    }


@app.get("/v1/guardrails/config")
def get_config() -> dict[str, object]:
    engine = get_engine()
    return {
        "default_action": engine.config.default_action.value,
        "category_actions": {k: v.value for k, v in engine.config.category_actions.items()},
        "confidence_threshold": engine.config.confidence_threshold,
        "categories": list(engine.catalog.all_categories),
        "benign_categories": sorted(engine.catalog.benign_categories),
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
def evaluate_prompt(request: EvaluateRequest) -> GuardrailResult:
    engine = get_engine()
    try:
        return engine.evaluate(request.prompt, mode_override=request.mode_override)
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


@app.get("/openai/v1/models")
@app.get("/v1/models")
def list_models() -> dict[str, object]:
    engine = get_engine()
    return {
        "object": "list",
        "data": [
            {
                "id": engine.config.llm_deployment,
                "object": "model",
                "owned_by": "microsoft-foundry",
            }
        ],
    }


@app.post("/openai/v1/chat/completions")
@app.post("/v1/chat/completions")
async def openai_chat_completions(
    request: Request,
    x_guardrail_mode: Literal["annotate", "block"] | None = Header(default=None),
) -> Response:
    """OpenAI-compatible drop-in chat completions endpoint protected by all 3 guardrail layers."""
    payload: dict[str, Any] = await request.json()
    messages = payload.get("messages")
    if not isinstance(messages, list):
        raise HTTPException(status_code=400, detail="'messages' must be a list.")

    engine = get_engine()
    proxy = get_proxy()
    prompt_text = extract_prompt_from_messages(messages)

    try:
        guardrail_result = engine.evaluate(prompt_text, mode_override=x_guardrail_mode)
    except DecisionAPIError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc

    guardrail_headers = build_guardrail_headers(guardrail_result, engine.config.rai_policy_name)
    logger.info(
        "guardrail_proxy category=%s action=%s blocked=%s confidence=%.4f latency_ms=%.2f",
        guardrail_result.category,
        guardrail_result.action,
        guardrail_result.blocked,
        guardrail_result.confidence,
        guardrail_result.latency_ms,
    )

    if guardrail_result.blocked:
        return JSONResponse(
            status_code=400,
            content=build_openai_block_payload(guardrail_result),
            headers=guardrail_headers,
        )

    if payload.get("stream"):
        return StreamingResponse(
            proxy.stream_chat_completion(payload),
            media_type="text/event-stream",
            headers=guardrail_headers,
        )

    upstream = await proxy.forward_chat_completion(payload)
    try:
        upstream_body = upstream.json()
    except ValueError:
        return Response(
            content=upstream.content,
            status_code=upstream.status_code,
            media_type=upstream.headers.get("content-type", "application/json"),
            headers=guardrail_headers,
        )

    return JSONResponse(
        status_code=upstream.status_code,
        content=upstream_body,
        headers=guardrail_headers,
    )
