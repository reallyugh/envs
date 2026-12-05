"""LLM summaries of kmon findings, behind any ChatClient (OpenAI-compatible, Tinker, ...).

    python -m envs.monitor.summarize -n shop                       # rules summary only, no model
    python -m envs.monitor.summarize -n shop --provider tinker-oai --model Qwen/Qwen3-8B --max-usd 0.05

The model sees only kmon's findings (names, reasons, messages), never secrets or full
manifests. Quality is graded in traces by which of a task's expected_signals the summary
mentions (envs.monitor.kmon.signal_hits).
"""

from __future__ import annotations

import argparse
import json
from typing import Any

from envs.monitor.kmon import analyze, collect, kubectl_runner, rules_summary

PROMPT = """You are an SRE assistant. Below are findings from a Kubernetes health check{scope}.
Write a summary for the on-call engineer in at most 5 sentences:
1) what is broken and which workloads are affected, 2) the most likely root cause, citing the specific reason
(for example ImagePullBackOff, OOMKilled, Unschedulable, NoEndpoints), 3) the single next kubectl command to confirm it.
Do not invent resources that are not in the findings. If there are no problems, say so in one sentence.

Findings (JSON):
{findings}"""


class Summarizer:
    name = "rules"

    def summarize(self, findings: list[dict[str, Any]], namespace: str | None = None) -> str:
        return rules_summary(findings, namespace)


class LLMSummarizer(Summarizer):
    def __init__(self, client, budget=None, max_findings: int = 40):
        self.client, self.budget, self.max_findings = client, budget, max_findings
        self.name = f"{client.provider}:{client.model}"

    def summarize(self, findings: list[dict[str, Any]], namespace: str | None = None) -> str:
        if not [f for f in findings if f["severity"] in ("error", "warning")]:
            return rules_summary(findings, namespace)
        prompt = PROMPT.format(scope=f" of namespace {namespace}" if namespace else "",
                               findings=json.dumps(findings[: self.max_findings], indent=1))
        if self.budget:
            self.budget.check(len(prompt) // 4)
        resp = self.client.chat([{"role": "user", "content": prompt}], [])
        if self.budget:
            self.budget.charge(resp.prompt_tokens, resp.completion_tokens, resp.cached_tokens)
        return resp.content.strip() or rules_summary(findings, namespace)


def main(argv: list[str] | None = None) -> int:
    from traces.budget import Budget, load_price
    from traces.clients import make_client

    ap = argparse.ArgumentParser(prog="python -m envs.monitor.summarize")
    ap.add_argument("-n", "--namespace")
    ap.add_argument("--kubeconfig")
    ap.add_argument("--context")
    ap.add_argument("--provider", choices=["rules", "tinker-oai", "tinker", "openai-compatible"], default="rules")
    ap.add_argument("--model")
    ap.add_argument("--base-url")
    ap.add_argument("--api-key-env")
    ap.add_argument("--max-usd", type=float, default=0.10)
    a = ap.parse_args(argv)
    findings = analyze(collect(kubectl_runner(a.kubeconfig, a.context), a.namespace))
    if a.provider == "rules":
        s: Summarizer = Summarizer()
    else:
        client = make_client(a.provider, a.model, a.base_url, a.api_key_env, temperature=0.2, max_tokens=400)
        s = LLMSummarizer(client, Budget(a.max_usd, load_price(a.model)))
    print(json.dumps({"summarizer": s.name, "summary": s.summarize(findings, a.namespace), "findings": findings}, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
