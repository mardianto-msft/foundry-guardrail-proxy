"""Hybrid GuardrailEngine orchestrating Layers 1-3 with annotate/block switching."""

from __future__ import annotations

from time import perf_counter
from typing import Literal

from .categories import CategoryCatalog, load_category_catalog
from .config import GuardrailAction, GuardrailConfig
from .decision_classifier import MicrosoftDecisionClassifier
from .foundry_rai import FoundryRaiPolicyClient
from .models import GuardrailResult, LayerFinding
from .prefilter import check_invalid_input


class GuardrailEngine:
    """Three-layer hybrid guardrail engine for AI prompts.

    Layer 1: Deterministic pre-filter (Invalid/Empty Input) — <1ms, zero API cost.
    Layer 2: Microsoft-Decision-1.1 semantic classifier across configured JSON categories.
    Layer 3: Microsoft Foundry custom RAI Policy (built-in Content Safety + Prompt Shields).
    """

    def __init__(
        self,
        config: GuardrailConfig | None = None,
        classifier: MicrosoftDecisionClassifier | None = None,
        catalog: CategoryCatalog | None = None,
    ) -> None:
        self.config = config or GuardrailConfig.from_env()
        self.catalog = catalog or load_category_catalog(self.config.categories_path)
        self.classifier = classifier or MicrosoftDecisionClassifier(
            self.config, catalog=self.catalog
        )

    def warmup(self) -> None:
        self.classifier.warmup()

    def close(self) -> None:
        self.classifier.close()

    def set_mode(
        self,
        default_action: Literal["annotate", "block"] | None = None,
        category_actions: dict[str, Literal["annotate", "block"]] | None = None,
        sync_foundry_rai_policy: bool = False,
    ) -> dict[str, object]:
        """Switch guardrail enforcement between 'annotate' and 'block' at runtime."""
        if default_action is not None:
            self.config.default_action = GuardrailAction(default_action)
        if category_actions is not None:
            for cat, act in category_actions.items():
                self.config.category_actions[cat] = GuardrailAction(act)

        rai_sync_result: dict[str, object] | None = None
        if sync_foundry_rai_policy and self.config.subscription_id:
            rai_client = FoundryRaiPolicyClient(self.config)
            rai_sync_result = rai_client.upsert_policy(self.config.default_action.value)

        return {
            "default_action": self.config.default_action.value,
            "category_actions": {k: v.value for k, v in self.config.category_actions.items()},
            "foundry_rai_synced": rai_sync_result is not None,
        }

    def evaluate(
        self,
        prompt: str,
        mode_override: Literal["annotate", "block"] | None = None,
    ) -> GuardrailResult:
        """Evaluate a prompt and return its category annotation and annotate/block decision."""
        started = perf_counter()
        layers: list[LayerFinding] = []

        # Layer 1: Deterministic invalid/empty input check
        prefilter_finding = check_invalid_input(
            prompt,
            category_name=self.catalog.prefilter_category.name,
        )
        layers.append(prefilter_finding)

        if prefilter_finding.triggered and prefilter_finding.category:
            category = prefilter_finding.category
            confidence = prefilter_finding.confidence or 1.0
            all_scores = {category: confidence}
            reason = (
                f"Prefilter detected '{category}' "
                f"({prefilter_finding.details.get('reason', 'invalid_input')})."
            )
        else:
            # Layer 2: Microsoft-Decision-1.1 calibrated semantic classification
            decision_finding, all_scores = self.classifier.classify(prompt)
            layers.append(decision_finding)
            # Layer 3: Record active Foundry RAI policy configuration (enforced on Foundry calls)
            layers.append(
                LayerFinding(
                    layer="foundry_rai",
                    triggered=False,
                    details={
                        "rai_policy_name": self.config.rai_policy_name,
                        "policy_mode": self.config.default_action.value,
                    },
                )
            )
            fallback_category = next(iter(self.catalog.categories))
            category = decision_finding.category or fallback_category
            confidence = decision_finding.confidence or 0.0
            reason = self.catalog.category_definitions.get(
                category, f"Classified as '{category}'."
            )

        action, blocked, configured_mode = self.config.resolve_decision(
            category=category,
            confidence=confidence,
            mode_override=mode_override,
            allowed_categories=self.catalog.allowed_categories,
            catalog_actions=self.catalog.category_actions,
        )
        elapsed_ms = round((perf_counter() - started) * 1000.0, 2)

        return GuardrailResult(
            prompt=prompt,
            category=category,
            confidence=confidence,
            action=action,
            blocked=blocked,
            is_sensitive=category not in self.catalog.allowed_categories,
            configured_mode=configured_mode.value,
            reason=reason,
            all_scores=all_scores,
            layers=layers,
            latency_ms=elapsed_ms,
        )
