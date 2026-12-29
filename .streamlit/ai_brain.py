#!/usr/bin/env python3
"""AI Brain interface — Unified AI Scientific Discovery Platform.

Platform identity (owner, 28 Dec 2026): "The brain is AI's, but the memory,
the rules and the trust belong to our Platform." This module is the socket
where an AI brain plugs in. The platform's own rules (locked criteria,
Failure Memory, hash chain, confidence labels, PASS/FAIL verdicts) never
live here and are never decided by the AI.

How it works
------------
- If an API key is present in the ENVIRONMENT, explanations come from an
  OpenAI-compatible chat-completions endpoint. The key is read from the
  environment only — never from code, never from chat, never written to
  disk by this module.
      AI_BRAIN_API_KEY   required to enable the AI brain
      AI_BRAIN_MODEL     model name (default: gpt-4o-mini)
      AI_BRAIN_BASE_URL  endpoint base (default: https://api.openai.com/v1)
  Any provider exposing POST {base}/chat/completions with a Bearer key
  works (OpenAI, Gemini's OpenAI-compatible endpoint, local servers, ...).
- If no key is set, or the call fails for any reason (network, rate limit,
  bad key, timeout), the module falls back to a rule-based explanation
  built only from the numbers/words it was given. The fallback is ALWAYS
  labelled as rule-based. It never claims to be AI.
- Every result carries: text, source ("ai" or "rule-based"), model (when
  AI), and a confidence label. An AI explanation is Hypothesis-level help
  for understanding; it is not evidence and never changes a verdict.

What the AI is asked to do here: explain a hypothesis/pattern in simple
words, say what would make it wrong, and suggest the cheapest next test.
The system prompt forbids inventing data, citations, or guarantees.
"""

import json
import os
import urllib.error
import urllib.request

USER_AGENT = "ScientificDiscoveryPlatform-AIBrain/0.1 (research prototype)"
DEFAULT_MODEL = "gpt-4o-mini"
DEFAULT_BASE_URL = "https://api.openai.com/v1"
TIMEOUT_SECONDS = 30

SYSTEM_PROMPT = (
    "You are the explanation brain inside a scientific discovery platform. "
    "Explain the given hypothesis or pattern in simple, clear English. "
    "Rules you must never break: do not invent data, numbers, citations or "
    "sources; do not claim proof, cause, or guaranteed success; a pattern "
    "is an association, not a cause; say clearly what evidence would make "
    "the hypothesis wrong; end with the cheapest next test. Keep it under "
    "180 words. The platform, not you, decides PASS/FAIL by locked criteria."
)


def status():
    """Honest state of the AI brain. Never returns the key itself."""
    key_set = bool(os.environ.get("AI_BRAIN_API_KEY", "").strip())
    return {
        "ai_connected": key_set,
        "model": os.environ.get("AI_BRAIN_MODEL", DEFAULT_MODEL) if key_set else None,
        "base_url": os.environ.get("AI_BRAIN_BASE_URL", DEFAULT_BASE_URL) if key_set else None,
        "mode": ("AI brain connected via environment key" if key_set else
                 "No AI key in environment — rule-based fallback only"),
    }


def _call_ai(prompt):
    """One chat-completions call. Returns (text, error). Key from env only."""
    key = os.environ.get("AI_BRAIN_API_KEY", "").strip()
    if not key:
        return None, "no AI_BRAIN_API_KEY in environment"
    model = os.environ.get("AI_BRAIN_MODEL", DEFAULT_MODEL)
    base = os.environ.get("AI_BRAIN_BASE_URL", DEFAULT_BASE_URL).rstrip("/")
    payload = json.dumps({
        "model": model,
        "messages": [
            {"role": "system", "content": SYSTEM_PROMPT},
            {"role": "user", "content": prompt},
        ],
        "temperature": 0.2,
    }).encode("utf-8")
    req = urllib.request.Request(
        f"{base}/chat/completions", data=payload, method="POST",
        headers={"User-Agent": USER_AGENT,
                 "Content-Type": "application/json",
                 "Authorization": f"Bearer {key}"})
    try:
        with urllib.request.urlopen(req, timeout=TIMEOUT_SECONDS) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        text = data["choices"][0]["message"]["content"].strip()
        if not text:
            return None, "AI returned an empty answer"
        return text, None
    except urllib.error.HTTPError as e:
        note = " (rate limit — try again later)" if e.code == 429 else ""
        return None, f"AI call failed: HTTP {e.code} {e.reason}{note}"
    except Exception as e:  # network, timeout, bad JSON — all honest
        return None, f"AI call failed: {type(e).__name__}: {e}"


# ------------------------------------------------------- rule-based fallback

def _rule_based_explanation(context):
    """Explanation built only from the given words/numbers. No AI claim."""
    hypothesis = (context.get("hypothesis") or "").strip()
    pattern = (context.get("pattern") or "").strip()
    verdict = (context.get("verdict") or "").strip()
    criteria = (context.get("criteria") or "").strip()
    problem = (context.get("problem") or "").strip()
    lines = []
    if problem:
        lines.append(f"Problem: {problem}")
    if pattern:
        lines.append(f"What the data showed: {pattern} "
                     "This is an association in the data, not proof of cause.")
    if hypothesis:
        lines.append(f"Hypothesis (an idea, not proof): {hypothesis}")
    if criteria:
        lines.append(f"Locked criteria, fixed before the test: {criteria}")
    if verdict:
        lines.append(
            f"Verdict by the locked criteria: {verdict}. "
            "PASS means the criteria were met on this data; FAIL means they "
            "were not; INCONCLUSIVE means the sample was too small to judge. "
            "None of these proves the hypothesis true or false in general.")
    lines.append(
        "What would make this wrong: new data where the pattern disappears "
        "or reverses under the same locked criteria.")
    lines.append(
        "Cheapest next test: collect a fresh, independent dataset, lock the "
        "same criteria before looking at it, and run the same test once.")
    return "\n\n".join(lines)


def explain(context):
    """Explain a hypothesis/pattern. context keys (all optional):
    problem, pattern, hypothesis, criteria, verdict.

    Returns {text, source: "ai"|"rule-based", model, confidence, note}.
    source is "ai" only when a real AI call succeeded.
    """
    context = context or {}
    prompt_parts = []
    for label, key in (("Problem", "problem"), ("Pattern found", "pattern"),
                       ("Hypothesis", "hypothesis"),
                       ("Locked criteria", "criteria"),
                       ("Test verdict", "verdict")):
        value = (context.get(key) or "").strip()
        if value:
            prompt_parts.append(f"{label}: {value}")
    prompt = "\n".join(prompt_parts) or "Explain what a hypothesis is."
    text, error = _call_ai(prompt)
    if text:
        return {
            "text": text,
            "source": "ai",
            "model": os.environ.get("AI_BRAIN_MODEL", DEFAULT_MODEL),
            "confidence": "Hypothesis",
            "note": ("AI explanation — help for understanding, not evidence. "
                     "The platform's locked criteria decide PASS/FAIL."),
        }
    return {
        "text": _rule_based_explanation(context),
        "source": "rule-based",
        "model": None,
        "confidence": "Hypothesis",
        "note": (f"Rule-based explanation (no AI used: {error}). "
                 "Built only from the words and numbers above; "
                 "not evidence."),
    }


if __name__ == "__main__":
    print(status())
    out = explain({
        "problem": "Semiconductor manufacturing defects",
        "pattern": "A model retrained with recent data scored AUC 0.6223 "
                   "versus 0.5150 for the static model.",
        "hypothesis": "Retraining with recent data improves defect prediction.",
        "criteria": "Margin >= +0.05 AUC and recalibrated AUC >= 0.60.",
        "verdict": "PASS",
    })
    print(f"Source: {out['source']} · Confidence: {out['confidence']}")
    print(out["text"])
    print(out["note"])
