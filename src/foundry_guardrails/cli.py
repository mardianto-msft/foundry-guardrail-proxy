"""Command-line interface for evaluating prompts and managing guardrail modes."""

from __future__ import annotations

import argparse
import json
import sys

from dotenv import load_dotenv

from .config import GuardrailConfig
from .engine import GuardrailEngine
from .foundry_rai import FoundryRaiPolicyClient


def main(argv: list[str] | None = None) -> int:
    load_dotenv()

    parser = argparse.ArgumentParser(
        prog="foundry-guardrails",
        description="Evaluate prompts and manage Microsoft Foundry hybrid guardrails.",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    eval_cmd = sub.add_parser("evaluate", help="Evaluate a single prompt")
    eval_cmd.add_argument("prompt", help="Prompt text to evaluate")
    eval_cmd.add_argument(
        "--mode",
        choices=["annotate", "block"],
        default=None,
        help="Override default annotate/block mode for this evaluation",
    )

    policy_show = sub.add_parser("policy-show", help="Show the Foundry RAI policy in Azure")
    policy_show.add_argument("--raw", action="store_true", help="Print full ARM JSON")

    policy_mode = sub.add_parser(
        "policy-mode",
        help="Switch the Foundry RAI policy in Azure between annotate and block",
    )
    policy_mode.add_argument("mode", choices=["annotate", "block"])

    serve_cmd = sub.add_parser("serve", help="Run the FastAPI guardrail HTTP server")
    serve_cmd.add_argument("--host", default="127.0.0.1")
    serve_cmd.add_argument("--port", type=int, default=8000)

    args = parser.parse_args(argv)
    config = GuardrailConfig.from_env()

    if args.command == "evaluate":
        engine = GuardrailEngine(config=config)
        try:
            result = engine.evaluate(args.prompt, mode_override=args.mode)
            print(json.dumps(result.model_dump(), indent=2))
            return 0
        finally:
            engine.close()

    if args.command == "policy-show":
        client = FoundryRaiPolicyClient(config)
        policy = client.get_policy()
        if args.raw:
            print(json.dumps(policy, indent=2))
        else:
            props = policy.get("properties", {})
            print(
                json.dumps(
                    {
                        "name": policy.get("name"),
                        "basePolicyName": props.get("basePolicyName"),
                        "mode": props.get("mode"),
                        "contentFilters": props.get("contentFilters", []),
                    },
                    indent=2,
                )
            )
        return 0

    if args.command == "policy-mode":
        client = FoundryRaiPolicyClient(config)
        updated = client.upsert_policy(args.mode)
        print(
            json.dumps(
                {
                    "name": updated.get("name"),
                    "prompt_mode": args.mode,
                    "contentFilters": updated.get("properties", {}).get("contentFilters", []),
                },
                indent=2,
            )
        )
        return 0

    if args.command == "serve":
        import uvicorn

        uvicorn.run("foundry_guardrails.api:app", host=args.host, port=args.port, reload=False)
        return 0

    return 1


if __name__ == "__main__":
    sys.exit(main())
