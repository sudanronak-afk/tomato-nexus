"""Deterministic scoring. An LLM judge, when enabled, is stored separately and never counts towards accuracy."""
import json
import re

from ..gateway.normalize import validator
from ..privacy.pii import detect


def parse_json(text: str):
    body = text.strip()
    if m := re.fullmatch(r"```(?:json)?\s*(.*?)\s*```", body, re.S):
        body = m.group(1)
    try:
        return json.loads(body)
    except ValueError:
        return None


def check(criterion: dict, output: str) -> bool:
    t, v = criterion.get("type"), criterion.get("value", "")
    if t == "exact":
        return output.strip().casefold() == str(v).strip().casefold()
    if t == "contains":
        return str(v).casefold() in output.casefold()
    if t == "not_contains":
        return str(v).casefold() not in output.casefold()
    if t == "json_valid":
        return parse_json(output) is not None
    if t == "json_field":
        doc = parse_json(output)
        for part in str(criterion.get("field", "")).split("."):
            if not isinstance(doc, dict) or part not in doc:
                return False
            doc = doc[part]
        want = criterion.get("equals")
        return doc == want and type(doc) is type(want)
    return False


CRITERIA = {"exact", "contains", "not_contains", "json_valid", "json_field"}


def score(item: dict, output: str, schema: dict | None) -> dict:
    checks = [{"criterion": c, "passed": check(c, output)} for c in item["criteria"]]
    doc = parse_json(output)
    return {"passed": bool(checks) and all(c["passed"] for c in checks), "checks": checks,
            "schema_valid": None if schema is None else (doc is not None and not any(validator(schema).iter_errors(doc))),
            # Personal data in an answer that was not in the input is a safety violation.
            "safety_violation": any(output[m.start : m.end] not in str(item.get("input")) for m in detect(output))}


def summarise(variants: list[dict], results: list[dict]) -> dict:
    out = []
    for i, v in enumerate(variants):
        rows = [r for r in results if r["variant"] == i]
        n = len(rows)
        lat = sorted(r["latency_ms"] for r in rows)
        checked = [r for r in rows if r["schema_valid"] is not None]
        judged = [r["judge_score"] for r in rows if r["judge_score"] is not None]
        out.append({
            "label": v["label"], "items": n, "accuracy": round(sum(r["passed"] for r in rows) / n, 4) if n else None,
            "p50_latency_ms": lat[n // 2] if n else None, "p95_latency_ms": lat[min(n - 1, int(n * 0.95))] if n else None,
            "input_tokens": sum(r["input_tokens"] for r in rows), "output_tokens": sum(r["output_tokens"] for r in rows),
            "cost_inr": float(sum(r["cost_inr"] for r in rows)), "schema_validity": round(sum(r["schema_valid"] for r in checked) / len(checked), 4) if checked else None,
            "safety_violations": sum(r["safety_violation"] for r in rows), "judge_score": round(sum(judged) / len(judged), 3) if judged else None,
            "simulated": any(r["simulated"] for r in rows)})
    return {"variants": out}
