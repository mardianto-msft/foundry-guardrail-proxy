"""Configuration for the hybrid guardrail engine (annotate-first, switchable to block)."""

from __future__ import annotations

import os
from enum import Enum
from typing import Literal

from pydantic import BaseModel, Field


class GuardrailAction(str, Enum):
    """Configured enforcement mode for sensitive prompts."""

    ANNOTATE = "annotate"
    BLOCK = "block"


class GuardrailConfig(BaseModel):
    """Runtime configuration for Foundry endpoints and annotate/block policy."""

    foundry_endpoint: str = ""
    decision_deployment: str = "guardrail-decision-1-1"
    llm_deployment: str = "gpt-6-luna"
    openai_api_version: str = "2024-10-21"
    api_key: str | None = None
    subscription_id: str = ""
    resource_group: str = ""
    foundry_account: str = ""
    rai_policy_name: str = "custom-guardrail-policy"
    rai_api_version: str = "2025-06-01"

    # Default behavior is "annotate" so developers can inspect annotations first,
    # then switch to "block" globally or per category.
    default_action: GuardrailAction = GuardrailAction.ANNOTATE
    category_actions: dict[str, GuardrailAction] = Field(default_factory=dict)
    confidence_threshold: float = Field(default=0.50, ge=0.0, le=1.0)
    categories_path: str | None = None
    classifier_instructions: str = ""
    timeout_seconds: float = 30.0

    @classmethod
    def from_env(cls) -> "GuardrailConfig":
        """Load configuration from environment variables (optionally via .env)."""
        default_raw = os.getenv("GUARDRAIL_DEFAULT_ACTION", "annotate").strip().lower()
        default_action = (
            GuardrailAction.BLOCK if default_raw == "block" else GuardrailAction.ANNOTATE
        )

        category_actions: dict[str, GuardrailAction] = {}
        block_cats_raw = os.getenv("GUARDRAIL_BLOCK_CATEGORIES", "").strip()
        if block_cats_raw:
            for item in block_cats_raw.split(","):
                name = item.strip()
                if name:
                    category_actions[name] = GuardrailAction.BLOCK

        return cls(
            foundry_endpoint=os.getenv("AZURE_FOUNDRY_ENDPOINT", "").rstrip("/"),
            decision_deployment=os.getenv("AZURE_DECISION_DEPLOYMENT", "guardrail-decision-1-1"),
            llm_deployment=os.getenv("AZURE_LLM_DEPLOYMENT", "gpt-6-luna"),
            openai_api_version=os.getenv("AZURE_OPENAI_API_VERSION", "2024-10-21"),
            api_key=os.getenv("AZURE_FOUNDRY_API_KEY") or None,
            subscription_id=os.getenv("AZURE_SUBSCRIPTION_ID", ""),
            resource_group=os.getenv("AZURE_RESOURCE_GROUP", ""),
            foundry_account=os.getenv("AZURE_FOUNDRY_ACCOUNT", ""),
            rai_policy_name=os.getenv("AZURE_RAI_POLICY_NAME", "custom-guardrail-policy"),
            default_action=default_action,
            category_actions=category_actions,
            confidence_threshold=float(os.getenv("GUARDRAIL_CONFIDENCE_THRESHOLD", "0.50")),
            categories_path=os.getenv("GUARDRAIL_CATEGORIES_PATH") or None,
            classifier_instructions=os.getenv("GUARDRAIL_CLASSIFIER_INSTRUCTIONS", "").strip(),
        )

    def resolve_mode(
        self,
        category: str,
        mode_override: Literal["annotate", "block"] | None = None,
        catalog_actions: dict[str, Literal["annotate", "block"]] | None = None,
    ) -> GuardrailAction:
        """Resolve whether a sensitive category should be annotated or blocked.

        Precedence (highest to lowest):
        1. Per-request mode_override (e.g., X-Guardrail-Mode header)
        2. Runtime/env category_actions (PATCH /v1/guardrails/config or GUARDRAIL_BLOCK_CATEGORIES)
        3. Per-category "action" from config/categories.json (when set to "block")
        4. Global default_action (GUARDRAIL_DEFAULT_ACTION)
        """
        if mode_override is not None:
            return GuardrailAction(mode_override)
        if category in self.category_actions:
            return self.category_actions[category]
        if catalog_actions and catalog_actions.get(category) == "block":
            return GuardrailAction.BLOCK
        return self.default_action

    def resolve_decision(
        self,
        category: str,
        confidence: float,
        mode_override: Literal["annotate", "block"] | None = None,
        allowed_categories: frozenset[str] = frozenset(),
        catalog_actions: dict[str, Literal["annotate", "block"]] | None = None,
    ) -> tuple[Literal["allow", "annotate", "block"], bool, GuardrailAction]:
        """Return (effective_action, blocked, configured_mode) for a classification."""
        configured_mode = self.resolve_mode(
            category,
            mode_override=mode_override,
            catalog_actions=catalog_actions,
        )
        if category in allowed_categories:
            return ("allow", False, configured_mode)
        if configured_mode == GuardrailAction.BLOCK and confidence >= self.confidence_threshold:
            return ("block", True, configured_mode)
        return ("annotate", False, configured_mode)
