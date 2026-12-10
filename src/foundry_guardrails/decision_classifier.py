"""Layer 2: Microsoft-Decision-1.1 semantic guardrail classifier."""

from __future__ import annotations

import logging
import os
from time import sleep
from typing import Any

import httpx
from azure.identity import DefaultAzureCredential, ManagedIdentityCredential

from .categories import CategoryCatalog, load_category_catalog
from .config import GuardrailConfig
from .models import LayerFinding

COGNITIVE_SCOPE = "https://cognitiveservices.azure.com/.default"
logger = logging.getLogger("foundry_guardrails.decision_classifier")


class DecisionAPIError(RuntimeError):
    """Raised when Microsoft-Decision-1.1 returns an error or invalid payload."""


class MicrosoftDecisionClassifier:
    """Client for Microsoft Foundry's Microsoft-Decision-1.1 /providers/microsoft/v1/systemone API."""

    def __init__(
        self,
        config: GuardrailConfig,
        catalog: CategoryCatalog | None = None,
        criteria: dict[str, str] | None = None,
        instructions: str | None = None,
    ) -> None:
        self.config = config
        loaded_catalog = catalog or load_category_catalog(config.categories_path)
        self.criteria = criteria or loaded_catalog.decision_criteria
        self.instructions = (instructions if instructions is not None else config.classifier_instructions).strip()
        if config.api_key:
            self._credential = None
        else:
            client_id = os.getenv("AZURE_CLIENT_ID", "").strip()
            self._credential = (
                ManagedIdentityCredential(client_id=client_id)
                if client_id
                else DefaultAzureCredential()
            )
        self._client = httpx.Client(timeout=config.timeout_seconds)

    def warmup(self) -> None:
        """Pre-fetch and cache the Entra ID token so the first request pays no auth latency."""
        if self._credential is None:
            return
        self._credential.get_token(COGNITIVE_SCOPE)

    def close(self) -> None:
        self._client.close()

    def _headers(self) -> dict[str, str]:
        headers = {"Content-Type": "application/json"}
        if self.config.api_key:
            headers["api-key"] = self.config.api_key
        else:
            assert self._credential is not None
            token = self._credential.get_token(COGNITIVE_SCOPE).token
            headers["Authorization"] = f"Bearer {token}"
        return headers

    @property
    def endpoint_url(self) -> str:
        if not self.config.foundry_endpoint:
            raise ValueError("AZURE_FOUNDRY_ENDPOINT must be configured.")
        return f"{self.config.foundry_endpoint.rstrip('/')}/providers/microsoft/v1/systemone"

    def classify(self, prompt: str) -> tuple[LayerFinding, dict[str, float]]:
        """Classify a prompt with Microsoft-Decision-1.1 and return (finding, all_scores)."""
        if not self.instructions:
            raise ValueError(
                "GUARDRAIL_CLASSIFIER_INSTRUCTIONS must be set in the environment."
            )
        payload = {
            "model": self.config.decision_deployment,
            "state": prompt,
            "questions": {
                "guardrail_category": {
                    "type": "choice",
                    "instructions": self.instructions,
                    "criteria": dict(self.criteria),
                }
            },
        }

        last_exc: Exception | None = None
        data: dict[str, Any] | None = None
        for attempt in range(5):
            try:
                response = self._client.post(
                    self.endpoint_url,
                    headers=self._headers(),
                    json=payload,
                )
                if response.status_code in (429, 500, 502, 503, 504) and attempt < 4:
                    retry_after = float(response.headers.get("Retry-After", 1.5 * (attempt + 1)))
                    delay = min(retry_after, 15.0)
                    logger.warning(
                        "Microsoft-Decision-1.1 returned HTTP %s (attempt %d/5); retrying in %.2fs",
                        response.status_code,
                        attempt + 1,
                        delay,
                    )
                    sleep(delay)
                    continue
                response.raise_for_status()
                data = response.json()
                break
            except httpx.HTTPError as exc:
                last_exc = exc
                if attempt < 4 and isinstance(exc, httpx.TransportError):
                    delay = 1.5 * (attempt + 1)
                    logger.warning(
                        "Microsoft-Decision-1.1 transport error (attempt %d/5): %s; retrying in %.2fs",
                        attempt + 1,
                        exc,
                        delay,
                    )
                    sleep(delay)
                    continue
                detail = ""
                if isinstance(exc, httpx.HTTPStatusError) and exc.response is not None:
                    detail = f" ({exc.response.status_code}: {exc.response.text[:300]})"
                raise DecisionAPIError(
                    f"Microsoft-Decision-1.1 request failed: {exc}{detail}"
                ) from exc

        if data is None:
            raise DecisionAPIError(f"Microsoft-Decision-1.1 request failed: {last_exc}")

        answers = data.get("answers")
        if not isinstance(answers, dict):
            raise DecisionAPIError(f"Missing 'answers' in Decision API response: {data}")

        answer = answers.get("guardrail_category")
        if not isinstance(answer, dict) or answer.get("type") != "choice":
            raise DecisionAPIError(f"Unexpected answer format: {answer}")

        choice = answer.get("choice")
        if not isinstance(choice, str) or choice not in self.criteria:
            raise DecisionAPIError(f"Unsupported category returned by model: {choice!r}")

        raw_probs = answer.get("probabilities") or answer.get("scores") or {}
        all_scores: dict[str, float] = {}
        if isinstance(raw_probs, dict):
            for k, v in raw_probs.items():
                if isinstance(v, (int, float)):
                    all_scores[str(k)] = round(float(v), 4)

        confidence = all_scores.get(choice, float(answer.get("probability", 1.0)))
        confidence = max(0.0, min(1.0, round(confidence, 4)))

        finding = LayerFinding(
            layer="microsoft_decision_1_1",
            triggered=True,
            category=choice,
            confidence=confidence,
            details={
                "model": data.get("model", self.config.decision_deployment),
                "usage": data.get("usage", {}),
            },
        )
        return finding, all_scores
