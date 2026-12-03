"""Font surface resolver: fold, alias, snap, quantise, budget.

One lookup walks five ordered stages.  The request is folded and parsed, the
family is resolved through the profile alias table, the style is checked
against the supported set, the weight is snapped to the hundred ladder and the
measurement is quantised into a bucket, and only then is the face charged
against the per-profile entropy budget.  A refused batch charges nothing.
"""

from __future__ import annotations

import math

MAX_FACES = 4
BUCKET = 8
WEIGHT_MIN = 100
WEIGHT_MAX = 900
WEIGHT_STEP = 100
PX_MAX = 4096
STYLES = ("italic", "normal")
REQUEST_PARAMS = ("px", "style", "weight")
_FAMILY_CHARS = frozenset("abcdefghijklmnopqrstuvwxyz0123456789 -")
_PROFILE_CHARS = frozenset("abcdefghijklmnopqrstuvwxyz0123456789-")


def fold_family(value):
    """Fold a family name: collapse whitespace, lowercase, bound the length."""
    if not isinstance(value, str):
        raise ValueError("invalid family")
    text = " ".join(value.lower().split())
    if not 1 <= len(text) <= 64 or any(ch not in _FAMILY_CHARS for ch in text):
        raise ValueError("invalid family")
    if text[0] == " " or text[-1] == " ":
        raise ValueError("invalid family")
    return text


def _fold_profile(value):
    if not isinstance(value, str):
        raise ValueError("invalid profile")
    text = value.strip().lower()
    if not 2 <= len(text) <= 24 or any(ch not in _PROFILE_CHARS for ch in text):
        raise ValueError("invalid profile")
    if not text[0].isalpha():
        raise ValueError("invalid profile")
    return text


def _fold_style(value):
    if not isinstance(value, str):
        raise ValueError("invalid style")
    text = value.strip().lower()
    if text not in STYLES:
        raise ValueError("invalid style")
    return text


def nearest_weight(value):
    """Snap a requested weight to the hundred ladder, with ties going lighter."""
    if not isinstance(value, int) or isinstance(value, bool):
        raise ValueError("invalid weight")
    if not 1 <= value <= 1000:
        raise ValueError("invalid weight")
    # Half-grid points round down to the lighter rung; integer-only inputs
    # make (step / 2 - 1) an exact half-down correction.
    snapped = ((value + WEIGHT_STEP // 2 - 1) // WEIGHT_STEP) * WEIGHT_STEP
    return max(WEIGHT_MIN, min(WEIGHT_MAX, snapped))


def bucket(px):
    """Quantise one advance measurement into a bucket index."""
    if not isinstance(px, (int, float)) or isinstance(px, bool):
        raise ValueError("invalid measure")
    if not math.isfinite(px) or not 0 <= px <= PX_MAX:
        raise ValueError("invalid measure")
    # Nearest grid line; a point landing exactly half a cell high rounds up.
    return int(math.floor(px / float(BUCKET) + 0.5))


def face_key(family, weight, style):
    """Return the canonical identity of one face."""
    return "%s|%d|%s" % (fold_family(family), nearest_weight(weight), _fold_style(style))


def parse_request(raw):
    """Parse ``<profile>|<family>|weight=n|style=s|px=f``."""
    if not isinstance(raw, str) or not raw.strip():
        raise ValueError("invalid request")
    parts = raw.split("|")
    if len(parts) < 2:
        raise ValueError("invalid request")
    profile = _fold_profile(parts[0])
    family = fold_family(parts[1])
    seen = {}
    warnings = []
    for part in parts[2:]:
        part = part.strip()
        if not part:
            continue
        field, sep, value = part.partition("=")
        field = field.strip().lower()
        if not sep or not field:
            raise ValueError("invalid request")
        if field not in REQUEST_PARAMS:
            warnings.append("unknown:" + field)
            continue
        if field in seen:
            warnings.append("duplicate:" + field)
            continue
        seen[field] = value.strip()
    if "px" not in seen:
        raise ValueError("invalid request")
    weight_text = seen.get("weight", "400")
    if not (weight_text.isascii() and weight_text.isdigit()):
        raise ValueError("invalid request")
    weight = int(weight_text)
    if not 1 <= weight <= 1000:
        raise ValueError("invalid request")
    style = _fold_style(seen.get("style", "normal"))
    px_text = seen["px"]
    try:
        px = float(px_text)
    except (TypeError, ValueError):
        raise ValueError("invalid request") from None
    if not math.isfinite(px) or not 0 <= px <= PX_MAX:
        raise ValueError("invalid request")
    return {
        "profile": profile,
        "family": family,
        "weight": weight,
        "style": style,
        "px": px,
        "warnings": sorted(set(warnings)),
    }


def _check_request(record):
    if not isinstance(record, dict):
        raise ValueError("invalid request")
    for field in ("profile", "family", "px"):
        if field not in record:
            raise ValueError("invalid request")
    weight = record.get("weight", 400)
    if not isinstance(weight, int) or isinstance(weight, bool) or not 1 <= weight <= 1000:
        raise ValueError("invalid request")
    px = record["px"]
    if not isinstance(px, (int, float)) or isinstance(px, bool):
        raise ValueError("invalid request")
    if not math.isfinite(px) or not 0 <= px <= PX_MAX:
        raise ValueError("invalid request")
    return {
        "profile": _fold_profile(record["profile"]),
        "family": fold_family(record["family"]),
        "weight": weight,
        "style": _fold_style(record.get("style", "normal")),
        "px": float(px),
    }


def _check_state(state):
    if not isinstance(state, dict):
        raise ValueError("invalid state")
    for field in ("families", "styles"):
        if not isinstance(state.get(field), (list, tuple)):
            raise ValueError("invalid state")
    for field in ("aliases", "faces"):
        if not isinstance(state.get(field), dict):
            raise ValueError("invalid state")
    if not isinstance(state.get("requests"), int) or isinstance(state.get("requests"), bool):
        raise ValueError("invalid state")
    for key, value in state["faces"].items():
        if not isinstance(key, str) or not isinstance(value, int) or isinstance(value, bool):
            raise ValueError("invalid state")
    for key, value in state["aliases"].items():
        if not isinstance(key, str) or not isinstance(value, str):
            raise ValueError("invalid state")


def _copy(state):
    return {
        "families": tuple(state["families"]),
        "aliases": dict(state["aliases"]),
        "styles": tuple(state["styles"]),
        "faces": dict(state["faces"]),
        "requests": state["requests"],
    }


def _resolve_family(state, family):
    return state["aliases"].get(family, family)


def _verdict(state, rec):
    family = _resolve_family(state, rec["family"])
    codes = []
    if family not in state["families"]:
        codes.append("unknown-family")
    if rec["style"] not in state["styles"]:
        codes.append("unsupported-style")
    weight = nearest_weight(rec["weight"])
    face = "%s|%d|%s" % (family, weight, rec["style"])
    if face not in state["faces"] and len(state["faces"]) >= MAX_FACES:
        codes.append("face-budget")
    return tuple(sorted(set(codes))), family, weight, face


def screen(state, request):
    """Return the verdict for one request against the profile surface."""
    _check_state(state)
    rec = _check_request(request) if not isinstance(request, str) else parse_request(request)
    codes, family, weight, face = _verdict(state, rec)
    return {
        "ok": not codes,
        "codes": codes,
        "family": family,
        "weight": weight,
        "bucket": bucket(rec["px"]),
        "face": face,
    }


def resolve(state, raws):
    """Resolve one batch of lookups and charge the entropy budget."""
    _check_state(state)
    if not isinstance(raws, (list, tuple)):
        raise ValueError("invalid batch")
    # Parse the whole batch before touching anything: a single failure must
    # leave the caller's profile untouched and record no faces.
    parsed = []
    for item in raws:
        if isinstance(item, str):
            parsed.append(parse_request(item))
        elif isinstance(item, dict):
            parsed.append(_check_request(item))
        else:
            raise ValueError("invalid request")
    snapshot = _copy(state)
    accepted = []
    reports = []
    for rec in parsed:
        codes, family, weight, face = _verdict(snapshot, rec)
        if codes:
            reports.append({"face": face, "codes": codes, "outcome": "refuse"})
            continue
        snapshot["faces"][face] = snapshot["faces"].get(face, 0) + 1
        snapshot["requests"] = snapshot["requests"] + 1
        accepted.append(face)
        reports.append({"face": face, "codes": (), "outcome": "serve"})
    reports.sort(key=lambda row: (row["face"], row["codes"]))
    return {
        "state": snapshot,
        "faces": tuple(sorted(set(accepted))),
        "buckets": tuple(bucket(rec["px"]) for rec in parsed),
        "reports": tuple(reports),
        "codes": [] if accepted else ["no-faces"],
    }


def summary(state):
    """Report the profile surface without mutating it."""
    _check_state(state)
    return {
        "families": len(state["families"]),
        "aliases": len(state["aliases"]),
        "faces": len(state["faces"]),
        "requests": state["requests"],
    }