"""Layer 4: check model execution parameters against the caller's tier.

``validate_params(tier, params)`` -> ``(True, cleaned)`` or ``(False, error)``.
Unknown parameter names are rejected, not silently dropped, so a client learns
about a typo instead of getting defaults. Pure, no I/O.
"""

from __future__ import annotations

import math

__all__ = ["ALLOWED_PARAMS", "TIER_LIMITS", "validate_params"]

TIER_LIMITS = {
    "free": {"max_tokens": 2048, "num_ctx": 8192},
    "paid": {"max_tokens": 8192, "num_ctx": 32768},
    "max": {"max_tokens": 8192, "num_ctx": 32768},   # org_store.VALID_TIERS has "max" too
}

ALLOWED_PARAMS = ("temperature", "top_p", "max_tokens", "num_ctx", "stop")

_DEFAULTS = {"temperature": 0.2, "top_p": 1.0}


def _is_number(value) -> bool:
    # NaN / Infinity (and 1e400, which parses to inf) are not usable numbers
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def validate_params(tier: str, params: dict | None):
    limits = TIER_LIMITS.get(tier)
    if limits is None:
        return False, f"unknown tier: {tier}"
    if params is None:
        params = {}
    if not isinstance(params, dict):
        return False, "params must be an object"
    unknown = sorted(str(k) for k in set(params) - set(ALLOWED_PARAMS))
    if unknown:
        return False, "unknown parameter(s): " + ", ".join(unknown)

    cleaned = dict(_DEFAULTS)
    cleaned["max_tokens"] = limits["max_tokens"]
    cleaned["num_ctx"] = limits["num_ctx"]
    ranges = {
        "temperature": (0.0, 2.0, False),
        "top_p": (0.0, 1.0, False),
        "max_tokens": (1, limits["max_tokens"], True),
        "num_ctx": (512, limits["num_ctx"], True),
    }
    for name, (lo, hi, integer) in ranges.items():
        if name not in params:
            continue
        value = params[name]
        if not _is_number(value):
            return False, f"{name} must be a number"
        if integer and int(value) != value:
            return False, f"{name} must be a whole number"
        if not lo <= value <= hi:
            where = f" on the {tier} plan" if integer and value > hi else ""
            return False, f"{name} must be between {lo:g} and {hi:g}{where}"
        cleaned[name] = int(value) if integer else float(value)

    if "stop" in params:
        stop = params["stop"]
        if isinstance(stop, str):
            stop = [stop]
        if not isinstance(stop, list) or len(stop) > 4 or not all(
                isinstance(s, str) and 0 < len(s) <= 64 for s in stop):
            return False, "stop must be up to 4 strings of 1-64 characters"
        cleaned["stop"] = list(stop)
    return True, cleaned
