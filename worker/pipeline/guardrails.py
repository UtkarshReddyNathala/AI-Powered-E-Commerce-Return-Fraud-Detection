"""Makes sure a model's answer is valid JSON in the expected shape.
It repairs small problems, and asks the model once more if it is still wrong.
"""

from __future__ import annotations

from json_repair import repair_json
from jsonschema import Draft202012Validator

from pipeline.llm import LLMResult, chat


def _extract_json(text: str) -> dict:
    """Fix common problems in the model's text and read the JSON object."""
    obj = repair_json(text, return_objects=True)
    if isinstance(obj, list) and obj:
        obj = obj[0]
    if not isinstance(obj, dict) or not obj:
        raise ValueError(f"no JSON object in model output: {text[:200]}")
    return obj


def parse_validated(
    result: LLMResult,
    schema: dict,
    *,
    role: str,
    system: str,
    user: str,
    agent: str | None = None,
) -> tuple[dict, LLMResult]:
    """Read and check the model's JSON answer.

    If the JSON is wrong, we ask the model once more, telling it what was wrong.
    Returns (the checked JSON, the result). If a second call was needed, the tokens,
    cost and time of both calls are added together.
    """
    validator = Draft202012Validator(schema)
    try:
        obj = _extract_json(result.text)
        errs = sorted(validator.iter_errors(obj), key=str)
        if not errs:
            return obj, result
        problem = "; ".join(e.message for e in errs[:5])
    except ValueError as e:
        problem = str(e)

    repair = chat(
        role,
        system,
        f"{user}\n\nYour previous reply was invalid: {problem}\n"
        f"Previous reply:\n{result.text}\n\n"
        f"Return ONLY valid JSON matching the schema. No prose, no code fences.",
        agent=agent,
        max_tokens=1400,
    )
    obj = _extract_json(repair.text)
    Draft202012Validator(schema).validate(obj)  # raises an error if it is still wrong (no third try)
    merged = LLMResult(
        text=repair.text,
        model=repair.model,
        tokens_in=result.tokens_in + repair.tokens_in,
        tokens_out=result.tokens_out + repair.tokens_out,
        cost_usd=round(result.cost_usd + repair.cost_usd, 6),
        latency_ms=result.latency_ms + repair.latency_ms,
        raw=repair.raw,
    )
    return obj, merged
