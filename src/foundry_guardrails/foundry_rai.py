"""Layer 2: Microsoft Foundry RAI Policy (Guardrail) ARM REST client."""

from __future__ import annotations

from typing import Any, Literal

import httpx
from azure.identity import DefaultAzureCredential

from .config import GuardrailConfig

ARM_SCOPE = "https://management.azure.com/.default"


class FoundryRaiPolicyClient:
    """Manage custom Microsoft Foundry RAI policies via Azure Resource Manager REST API."""

    def __init__(self, config: GuardrailConfig) -> None:
        self.config = config
        self._credential = DefaultAzureCredential()

    @property
    def policy_url(self) -> str:
        if not self.config.subscription_id:
            raise ValueError("AZURE_SUBSCRIPTION_ID is required to manage Foundry RAI policies.")
        return (
            f"https://management.azure.com/subscriptions/{self.config.subscription_id}"
            f"/resourceGroups/{self.config.resource_group}"
            f"/providers/Microsoft.CognitiveServices/accounts/{self.config.foundry_account}"
            f"/raiPolicies/{self.config.rai_policy_name}"
            f"?api-version={self.config.rai_api_version}"
        )

    def _headers(self) -> dict[str, str]:
        token = self._credential.get_token(ARM_SCOPE).token
        return {
            "Authorization": f"Bearer {token}",
            "Content-Type": "application/json",
        }

    def get_policy(self) -> dict[str, Any]:
        """Fetch the current Foundry RAI policy definition."""
        with httpx.Client(timeout=self.config.timeout_seconds) as client:
            resp = client.get(self.policy_url, headers=self._headers())
            resp.raise_for_status()
            return resp.json()

    def build_policy_body(self, mode: Literal["annotate", "block"]) -> dict[str, Any]:
        """Build a Foundry RAI policy body where Prompt filters annotate or block."""
        prompt_blocking = mode == "block"
        return {
            "properties": {
                "basePolicyName": "Microsoft.DefaultV2",
                "mode": "Asynchronous_filter",
                "contentFilters": [
                    {
                        "name": "Hate",
                        "enabled": True,
                        "blocking": prompt_blocking,
                        "severityThreshold": "Medium",
                        "source": "Prompt",
                    },
                    {
                        "name": "Hate",
                        "enabled": True,
                        "blocking": True,
                        "severityThreshold": "Medium",
                        "source": "Completion",
                    },
                    {
                        "name": "Sexual",
                        "enabled": True,
                        "blocking": prompt_blocking,
                        "severityThreshold": "Medium",
                        "source": "Prompt",
                    },
                    {
                        "name": "Sexual",
                        "enabled": True,
                        "blocking": True,
                        "severityThreshold": "Medium",
                        "source": "Completion",
                    },
                    {
                        "name": "Violence",
                        "enabled": True,
                        "blocking": prompt_blocking,
                        "severityThreshold": "Medium",
                        "source": "Prompt",
                    },
                    {
                        "name": "Violence",
                        "enabled": True,
                        "blocking": True,
                        "severityThreshold": "Medium",
                        "source": "Completion",
                    },
                    {
                        "name": "Selfharm",
                        "enabled": True,
                        "blocking": prompt_blocking,
                        "severityThreshold": "Medium",
                        "source": "Prompt",
                    },
                    {
                        "name": "Selfharm",
                        "enabled": True,
                        "blocking": True,
                        "severityThreshold": "Medium",
                        "source": "Completion",
                    },
                    {
                        "name": "Jailbreak",
                        "enabled": True,
                        "blocking": prompt_blocking,
                        "source": "Prompt",
                    },
                    {
                        "name": "Indirect Attack",
                        "enabled": True,
                        "blocking": prompt_blocking,
                        "source": "Prompt",
                    },
                ],
            }
        }

    def upsert_policy(self, mode: Literal["annotate", "block"] = "annotate") -> dict[str, Any]:
        """Create or update the custom Foundry RAI policy in annotate or block mode."""
        body = self.build_policy_body(mode)
        with httpx.Client(timeout=self.config.timeout_seconds) as client:
            resp = client.put(self.policy_url, headers=self._headers(), json=body)
            resp.raise_for_status()
            return resp.json()
