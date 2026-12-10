"""Dynamic guardrail category loader backed by config/categories.json."""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, Field, field_validator

CategoryAction = Literal["allow", "annotate", "block"]
PrefilterAction = Literal["annotate", "block"]


class CategorySpec(BaseModel):
    """Definition of a single semantic guardrail category."""

    criteria: str = Field(min_length=1)
    action: CategoryAction = "annotate"


class PrefilterCategorySpec(BaseModel):
    """Definition of the Layer 1 deterministic invalid-input category."""

    name: str = "Invalid/Empty Input"
    action: PrefilterAction = "annotate"
    description: str = (
        "Empty strings, whitespace-only input, punctuation/symbol-only input, "
        "repeated single characters, or meaningless keyboard-mash gibberish."
    )


class CategoryCatalog(BaseModel):
    """Full set of guardrail categories loaded from JSON."""

    prefilter_category: PrefilterCategorySpec = Field(default_factory=PrefilterCategorySpec)
    categories: dict[str, CategorySpec]

    @field_validator("categories")
    @classmethod
    def _validate_min_categories(cls, value: dict[str, CategorySpec]) -> dict[str, CategorySpec]:
        if len(value) < 2:
            raise ValueError(
                "At least 2 semantic categories are required for Microsoft-Decision-1.1 'choice'."
            )
        return value

    @property
    def decision_criteria(self) -> dict[str, str]:
        return {name: spec.criteria for name, spec in self.categories.items()}

    @property
    def allowed_categories(self) -> frozenset[str]:
        return frozenset(name for name, spec in self.categories.items() if spec.action == "allow")

    @property
    def category_actions(self) -> dict[str, PrefilterAction]:
        actions: dict[str, PrefilterAction] = {
            name: spec.action
            for name, spec in self.categories.items()
            if spec.action in ("annotate", "block")
        }
        actions[self.prefilter_category.name] = self.prefilter_category.action
        return actions

    @property
    def all_categories(self) -> tuple[str, ...]:
        return (*self.categories.keys(), self.prefilter_category.name)

    @property
    def category_definitions(self) -> dict[str, str]:
        defs = self.decision_criteria
        defs[self.prefilter_category.name] = self.prefilter_category.description
        return defs


def resolve_categories_path(path: str | Path | None = None) -> Path:
    """Locate categories.json from explicit path, GUARDRAIL_CATEGORIES_PATH, or default locations."""
    raw = path or os.getenv("GUARDRAIL_CATEGORIES_PATH")
    if raw:
        resolved = Path(raw).expanduser().resolve()
        if not resolved.is_file():
            raise FileNotFoundError(f"Guardrail categories config not found: {resolved}")
        return resolved

    candidates = (
        Path.cwd() / "config" / "categories.json",
        Path(__file__).resolve().parents[2] / "config" / "categories.json",
        Path("/app/config/categories.json"),
    )
    for candidate in candidates:
        if candidate.is_file():
            return candidate

    raise FileNotFoundError(
        "Could not locate config/categories.json. Set GUARDRAIL_CATEGORIES_PATH or place "
        "categories.json in ./config/."
    )


def load_category_catalog(path: str | Path | None = None) -> CategoryCatalog:
    """Load and validate guardrail categories from JSON."""
    config_path = resolve_categories_path(path)
    data = json.loads(config_path.read_text(encoding="utf-8"))
    return CategoryCatalog.model_validate(data)

