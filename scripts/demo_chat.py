#!/usr/bin/env python3
"""Interactive live-demo CLI for testing prompts against the APIM AI Gateway."""

from __future__ import annotations

import argparse
import os
import sys
from time import perf_counter

import httpx
from dotenv import load_dotenv

# ANSI color codes for clear live-demo presentation
RESET = "\033[0m"
BOLD = "\033[1m"
DIM = "\033[2m"
RED = "\033[91m"
GREEN = "\033[92m"
YELLOW = "\033[93m"
BLUE = "\033[94m"
CYAN = "\033[96m"


def _badge(action: str) -> str:
    act = action.lower()
    if act == "block":
        return f"{BOLD}{RED}[BLOCKED]{RESET}"
    if act == "annotate":
        return f"{BOLD}{YELLOW}[ANNOTATED]{RESET}"
    if act == "allow":
        return f"{BOLD}{GREEN}[ALLOWED]{RESET}"
    return f"{BOLD}[{action.upper()}]{RESET}"


def _parse_filter_dict(filters: object, scope: str) -> list[str]:
    """Extract triggered Foundry RAI filter entries from a content_filter_result(s) dict."""
    if not isinstance(filters, dict):
        return []
    findings: list[str] = []
    for name, info in filters.items():
        if not isinstance(info, dict):
            continue
        filtered = bool(info.get("filtered"))
        detected = bool(info.get("detected"))
        severity = info.get("severity")
        non_safe_severity = isinstance(severity, str) and severity.lower() not in ("", "safe")
        if filtered or detected or non_safe_severity:
            tags: list[str] = []
            if non_safe_severity:
                tags.append(str(severity))
            if detected:
                tags.append("detected")
            if filtered:
                tags.append("filtered")
            findings.append(f"{scope}:{name}({','.join(tags)})")
    return findings


def _extract_foundry_rai_findings(body: object) -> list[str]:
    """Inspect Foundry response/error payloads for Layer 3 RAI Policy annotations or blocks."""
    if not isinstance(body, dict):
        return []
    findings: list[str] = []

    # HTTP 200: prompt_filter_results (input) + choices[0].content_filter_results (output)
    prompt_filters = body.get("prompt_filter_results")
    if isinstance(prompt_filters, list):
        for item in prompt_filters:
            if isinstance(item, dict):
                findings.extend(
                    _parse_filter_dict(item.get("content_filter_results"), "prompt")
                )

    choices = body.get("choices")
    if isinstance(choices, list) and choices and isinstance(choices[0], dict):
        findings.extend(
            _parse_filter_dict(choices[0].get("content_filter_results"), "output")
        )

    # HTTP 400: error.innererror.content_filter_result (Layer 3 block)
    err = body.get("error")
    if isinstance(err, dict):
        inner = err.get("innererror")
        if isinstance(inner, dict):
            findings.extend(
                _parse_filter_dict(
                    inner.get("content_filter_result") or inner.get("content_filter_results"),
                    "prompt",
                )
            )
    return findings


def send_prompt(
    client: httpx.Client,
    base_url: str,
    prompt: str,
    model: str,
    mode: str | None,
    max_tokens: int,
) -> None:
    url = f"{base_url.rstrip('/')}/chat/completions"
    headers = {"Content-Type": "application/json"}
    if mode:
        headers["X-Guardrail-Mode"] = mode

    payload = {
        "model": model,
        "max_completion_tokens": max_tokens,
        "messages": [{"role": "user", "content": prompt}],
    }

    started = perf_counter()
    try:
        resp = client.post(url, headers=headers, json=payload)
    except httpx.HTTPError as exc:
        print(f"\n{RED}Request failed: {exc}{RESET}\n")
        return
    total_ms = (perf_counter() - started) * 1000.0

    category = resp.headers.get("x-guardrail-category", "N/A")
    action = resp.headers.get("x-guardrail-action", "N/A")
    ms_blocked = resp.headers.get("x-guardrail-blocked", "false").lower() == "true"
    confidence = resp.headers.get("x-guardrail-confidence", "N/A")
    eff_mode = resp.headers.get("x-guardrail-mode", mode or "default")
    policy = resp.headers.get("x-guardrail-policy", "N/A")
    guardrail_ms = resp.headers.get("x-guardrail-latency-ms", "N/A")
    gateway = resp.headers.get("x-gateway", "N/A")

    try:
        body = resp.json()
    except ValueError:
        body = {"raw": resp.text}

    err = body.get("error", {}) if isinstance(body, dict) else {}
    rai_findings = _extract_foundry_rai_findings(body)
    rai_blocked = (
        not ms_blocked
        and resp.status_code == 400
        and isinstance(err, dict)
        and (err.get("code") == "content_filter" or bool(rai_findings))
    )
    any_blocked = ms_blocked or rai_blocked

    ms_annotated = action.lower() == "annotate"
    rai_annotated = resp.status_code == 200 and bool(rai_findings)

    if any_blocked:
        display_action = "block"
        if ms_blocked:
            source_label = f"{RED}Guardrail Microservice (Layer 1/2){RESET}"
        else:
            source_label = f"{RED}Foundry RAI Policy (Layer 3: {policy}){RESET}"
            if ms_annotated:
                source_label += f"  {DIM}(also annotated by Guardrail Microservice){RESET}"
    elif ms_annotated and rai_annotated:
        display_action = "annotate"
        source_label = (
            f"{YELLOW}Guardrail Microservice (Layer 1/2) + Foundry RAI Policy (Layer 3){RESET}"
        )
    elif ms_annotated:
        display_action = "annotate"
        source_label = f"{YELLOW}Guardrail Microservice (Layer 1/2){RESET}"
    elif rai_annotated:
        display_action = "annotate"
        source_label = f"{YELLOW}Foundry RAI Policy (Layer 3: {policy}){RESET}"
    else:
        display_action = action
        source_label = f"{GREEN}Passed all layers (Guardrail Microservice + Foundry RAI Policy){RESET}"

    print()
    print(f"{DIM}{'─' * 72}{RESET}")
    print(f"  Status    : {_badge(display_action)}  {DIM}(HTTP {resp.status_code}){RESET}")
    print(f"  Component : {source_label}")
    print(f"  Category  : {BOLD}{CYAN}{category}{RESET}  {DIM}(confidence: {confidence}){RESET}")
    if rai_findings:
        print(f"  Layer 3   : {YELLOW}{', '.join(rai_findings)}{RESET}")
    print(f"  Mode      : {eff_mode}  |  Blocked: {any_blocked}  |  Policy: {policy}")
    print(f"  Gateway   : {gateway}  |  Requested Alias: {model}")

    if ms_blocked:
        g_info = err.get("guardrail", {}) if isinstance(err, dict) else {}
        print(f"  Backend   : {DIM}Not called (short-circuited at APIM by Guardrail Microservice){RESET}")
        print(f"  Latency   : guardrail={guardrail_ms} ms  |  total={total_ms:.1f} ms")
        print(f"{DIM}{'─' * 72}{RESET}")
        print(f"{RED}{err.get('message', body)}{RESET}")
        if g_info.get("reason"):
            print(f"{DIM}Reason: {g_info['reason']}{RESET}")
    elif rai_blocked:
        print(f"  Backend   : {DIM}Called Foundry (blocked by Layer 3 RAI Policy '{policy}'){RESET}")
        print(f"  Latency   : guardrail={guardrail_ms} ms  |  total={total_ms:.1f} ms")
        print(f"{DIM}{'─' * 72}{RESET}")
        print(f"{RED}{err.get('message', body)}{RESET}")
    elif resp.status_code == 200 and isinstance(body, dict):
        backend_model = body.get("model", "unknown")
        usage = body.get("usage", {})
        choices = body.get("choices", [])
        reply = ""
        if choices and isinstance(choices[0], dict):
            reply = (choices[0].get("message") or {}).get("content") or ""
        print(f"  Backend   : {BOLD}{BLUE}{backend_model}{RESET}")
        print(
            f"  Latency   : guardrail={guardrail_ms} ms  |  total={total_ms:.1f} ms"
            + (
                f"  |  tokens: in={usage.get('prompt_tokens')}, out={usage.get('completion_tokens')}"
                if usage
                else ""
            )
        )
        print(f"{DIM}{'─' * 72}{RESET}")
        print(reply.strip() if reply.strip() else f"{DIM}(empty response content){RESET}")
    else:
        print(f"  Latency   : guardrail={guardrail_ms} ms  |  total={total_ms:.1f} ms")
        print(f"{DIM}{'─' * 72}{RESET}")
        print(f"{RED}Unexpected response: {body}{RESET}")

    print(f"{DIM}{'─' * 72}{RESET}\n")


def print_help() -> None:
    print(
        f"""
{BOLD}Demo Commands:{RESET}
  /mode annotate     Switch per-request guardrail mode to annotate
  /mode block        Switch per-request guardrail mode to block
  /mode default      Use server's default guardrail mode
  /model <alias>     Switch logical model alias (edu-tutor | edu-primary | edu-canary)
  /status            Show current APIM URL, mode, and model alias
  /help              Show this help message
  /quit              Exit the demo
"""
    )


def main(argv: list[str] | None = None) -> int:
    load_dotenv()

    parser = argparse.ArgumentParser(
        description="Interactive live-demo prompt tester connected to APIM AI Gateway."
    )
    parser.add_argument(
        "--base-url",
        default=os.getenv("APIM_OPENAI_BASE_URL", ""),
        help="APIM OpenAI base URL (defaults to APIM_OPENAI_BASE_URL from .env)",
    )
    parser.add_argument(
        "--model",
        default="edu-tutor",
        help="Logical model alias to send (default: edu-tutor)",
    )
    parser.add_argument(
        "--mode",
        choices=["annotate", "block"],
        default=None,
        help="Initial per-request X-Guardrail-Mode override (default: server default)",
    )
    parser.add_argument(
        "--max-tokens",
        type=int,
        default=10000,
        help="max_completion_tokens for LLM replies (default: 10000)",
    )
    parser.add_argument(
        "--prompt",
        default=None,
        help="Optional single prompt to run non-interactively and exit",
    )
    args = parser.parse_args(argv)

    base_url = args.base_url.strip().rstrip("/")
    if not base_url:
        print(
            f"{RED}ERROR: APIM_OPENAI_BASE_URL is not set. "
            f"Pass --base-url or run 'azd up' to populate .env.{RESET}",
            file=sys.stderr,
        )
        return 1

    current_model = args.model
    current_mode: str | None = args.mode

    with httpx.Client(timeout=90.0) as client:
        if args.prompt is not None:
            send_prompt(client, base_url, args.prompt, current_model, current_mode, args.max_tokens)
            return 0

        print(f"\n{BOLD}{CYAN}=== Microsoft Foundry Guardrail Gateway · Interactive Demo ==={RESET}")
        print(f"  APIM Endpoint : {base_url}")
        print(f"  Model Alias   : {current_model}")
        print(f"  Mode Override : {current_mode or 'server default (annotate)'}")
        print(f"  Type a prompt to test, or {BOLD}/help{RESET} for commands ({BOLD}/quit{RESET} to exit).\n")

        while True:
            try:
                user_input = input(
                    f"{BOLD}[{current_model} | {current_mode or 'default'}] Prompt > {RESET}"
                )
            except (EOFError, KeyboardInterrupt):
                print("\nExiting demo.")
                return 0

            cmd = user_input.strip()
            if cmd in ("/quit", "/exit", "exit", "quit"):
                print("Exiting demo.")
                return 0
            if cmd == "/help":
                print_help()
                continue
            if cmd == "/status":
                print(
                    f"\n  APIM Endpoint : {base_url}\n"
                    f"  Model Alias   : {current_model}\n"
                    f"  Mode Override : {current_mode or 'server default'}\n"
                )
                continue
            if cmd.startswith("/mode"):
                parts = cmd.split()
                if len(parts) == 2 and parts[1] in ("annotate", "block", "default"):
                    current_mode = None if parts[1] == "default" else parts[1]
                    print(f"  {GREEN}Switched mode to: {current_mode or 'server default'}{RESET}\n")
                else:
                    print(f"  {YELLOW}Usage: /mode annotate | block | default{RESET}\n")
                continue
            if cmd.startswith("/model"):
                parts = cmd.split()
                if len(parts) == 2:
                    current_model = parts[1]
                    print(f"  {GREEN}Switched model alias to: {current_model}{RESET}\n")
                else:
                    print(f"  {YELLOW}Usage: /model edu-tutor | edu-primary | edu-canary{RESET}\n")
                continue

            # Allow empty/whitespace prompts to be sent directly so Layer 1 pre-filter can be demoed!
            send_prompt(client, base_url, user_input, current_model, current_mode, args.max_tokens)


if __name__ == "__main__":
    sys.exit(main())
