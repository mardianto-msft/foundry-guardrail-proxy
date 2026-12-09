"""Data models for guardrail evaluation requests, annotations, and decisions."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field


class LayerFinding(BaseModel):
    """Output from an individual guardrail layer."""

    layer: Literal["prefilter", "foundry_rai", "microsoft_decision_1_1"]
    triggered: bool
    category: str | None = None
    confidence: float | None = Field(default=None, ge=0.0, le=1.0)
    details: dict[str, Any] = Field(default_factory=dict)


class GuardrailResult(BaseModel):
    """Structured result returned by GuardrailEngine.evaluate()."""

    prompt: str
    category: str
    confidence: float = Field(ge=0.0, le=1.0)
    action: Literal["allow", "annotate", "block"]
    blocked: bool
    is_sensitive: bool
    configured_mode: Literal["annotate", "block"]
    reason: str
    all_scores: dict[str, float] = Field(default_factory=dict)
    layers: list[LayerFinding] = Field(default_factory=list)
    latency_ms: float = 0.0


class EvaluateRequest(BaseModel):
    """HTTP request payload for evaluating a single prompt."""

    prompt: str
    mode_override: Literal["annotate", "block"] | None = None


class BatchEvaluateRequest(BaseModel):
    """HTTP request payload for evaluating multiple prompts."""

    prompts: list[str]
    mode_override: Literal["annotate", "block"] | None = None


class ModeUpdateRequest(BaseModel):
    """HTTP request payload to switch global or per-category annotate/block mode."""

    default_action: Literal["annotate", "block"] | None = None
    category_actions: dict[str, Literal["annotate", "block"]] | None = None
    sync_foundry_rai_policy: bool = False
