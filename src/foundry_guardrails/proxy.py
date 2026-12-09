"""OpenAI-compatible proxy forwarding approved/annotated prompts to a Foundry LLM deployment."""

from __future__ import annotations

from collections.abc import AsyncIterator
from typing import Any

import httpx
from azure.identity import DefaultAzureCredential

from .config import GuardrailConfig
from .models import GuardrailResult

COGNITIVE_SCOPE = "https://cognitiveservices.azure.com/.default"


def extract_prompt_from_messages(messages: list[dict[str, Any]]) -> str:
    """Extract the latest user message text from an OpenAI chat messages array."""
    for msg in reversed(messages):
        if msg.get("role") != "user":
            continue
        content = msg.get("content", "")
        if isinstance(content, str):
            return content
        if isinstance(content, list):
            parts = [
                str(part.get("text", ""))
                for part in content
                if isinstance(part, dict) and part.get("type") == "text"
            ]
            return "\n".join(parts)
    return ""


def build_guardrail_headers(result: GuardrailResult, rai_policy_name: str) -> dict[str, str]:
    """Build standard X-Guardrail-* annotation headers attached to every proxy response."""
    return {
        "X-Guardrail-Category": result.category,
        "X-Guardrail-Action": result.action,
        "X-Guardrail-Blocked": str(result.blocked).lower(),
        "X-Guardrail-Confidence": f"{result.confidence:.4f}",
        "X-Guardrail-Mode": result.configured_mode,
        "X-Guardrail-Policy": rai_policy_name,
        "X-Guardrail-Latency-Ms": f"{result.latency_ms:.2f}",
    }


def build_openai_block_payload(result: GuardrailResult) -> dict[str, Any]:
    """Return an OpenAI-compatible 400 content_filter error payload when a prompt is blocked."""
    return {
        "error": {
            "message": (
                f"Prompt blocked by education guardrail (category: '{result.category}', "
                f"confidence: {result.confidence:.2f})."
            ),
            "type": "invalid_request_error",
            "param": "messages",
            "code": "content_filter",
            "guardrail": {
                "category": result.category,
                "confidence": result.confidence,
                "action": result.action,
                "blocked": result.blocked,
                "reason": result.reason,
            },
        }
    }


class FoundryLLMProxy:
    """Forwards approved/annotated chat completion requests to Microsoft Foundry."""

    def __init__(self, config: GuardrailConfig) -> None:
        self.config = config
        self._credential = None if config.api_key else DefaultAzureCredential()
        self._client = httpx.AsyncClient(timeout=120.0)

    async def aclose(self) -> None:
        await self._client.aclose()

    def _headers(self) -> dict[str, str]:
        headers = {
            "Content-Type": "application/json",
            "x-policy-id": self.config.rai_policy_name,
        }
        if self.config.api_key:
            headers["api-key"] = self.config.api_key
        else:
            assert self._credential is not None
            token = self._credential.get_token(COGNITIVE_SCOPE).token
            headers["Authorization"] = f"Bearer {token}"
        return headers

    def _chat_completions_url(self, deployment: str) -> str:
        if not self.config.foundry_endpoint:
            raise ValueError("AZURE_FOUNDRY_ENDPOINT must be configured.")
        return (
            f"{self.config.foundry_endpoint.rstrip('/')}"
            f"/openai/deployments/{deployment}/chat/completions"
            f"?api-version={self.config.openai_api_version}"
        )

    def resolve_deployment(self, requested_model: str | None) -> str:
        if requested_model and requested_model.strip():
            return requested_model.strip()
        return self.config.llm_deployment

    async def forward_chat_completion(
        self,
        payload: dict[str, Any],
    ) -> httpx.Response:
        """Forward a non-streaming chat completion request to Foundry."""
        deployment = self.resolve_deployment(payload.get("model"))
        url = self._chat_completions_url(deployment)
        return await self._client.post(url, headers=self._headers(), json=payload)

    async def stream_chat_completion(
        self,
        payload: dict[str, Any],
    ) -> AsyncIterator[bytes]:
        """Stream an SSE chat completion response from Foundry."""
        deployment = self.resolve_deployment(payload.get("model"))
        url = self._chat_completions_url(deployment)
        async with self._client.stream("POST", url, headers=self._headers(), json=payload) as resp:
            if resp.status_code >= 400:
                body = await resp.aread()
                yield body
                return
            async for chunk in resp.aiter_bytes():
                yield chunk
