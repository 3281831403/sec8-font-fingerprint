"""Public smoke tests for the font surface resolver."""

from __future__ import annotations

import pytest

from fontfp import bucket, face_key, fold_family, nearest_weight, parse_request, resolve, screen, summary


def _state(families=(), aliases=None, styles=("normal",), faces=None, requests=0):
    return {
        "families": tuple(families),
        "aliases": dict(aliases or {}),
        "styles": tuple(styles),
        "faces": dict(faces or {}),
        "requests": requests,
    }


def test_family_folding_and_profile_rules() -> None:
    assert fold_family("  Inter   Var ") == "inter var"
    assert fold_family("Source Sans-3") == "source sans-3"
    with pytest.raises(ValueError):
        fold_family("Inter@Var")
    record = parse_request("  Prof-1 | Inter   Var | weight=550 | style=ITALIC | px=12.4 | zz=1 ")
    assert record["profile"] == "prof-1"
    assert record["family"] == "inter var"
    assert record["weight"] == 550
    assert record["style"] == "italic"
    assert record["px"] == 12.4
    assert record["warnings"] == ["unknown:zz"]
    duplicate = parse_request("prof-1|inter|weight=300|weight=700|px=1")
    assert duplicate["weight"] == 300
    assert duplicate["warnings"] == ["duplicate:weight"]


def test_weight_ladder_ties_go_lighter() -> None:
    assert nearest_weight(550) == 500
    assert nearest_weight(450) == 400
    assert nearest_weight(551) == 600
    assert nearest_weight(1) == 100
    assert nearest_weight(1000) == 900
    assert nearest_weight(700) == 700
    with pytest.raises(ValueError):
        nearest_weight(0)
    with pytest.raises(ValueError):
        nearest_weight(1200)
    with pytest.raises(ValueError):
        nearest_weight(True)


def test_measure_quantisation() -> None:
    assert bucket(0.0) == 0
    assert bucket(3.9) == 0
    assert bucket(4.0) == 1
    assert bucket(7.99) == 1
    assert bucket(12.0) == 2
    with pytest.raises(ValueError):
        bucket(-1.0)


def test_alias_resolution_and_style_support() -> None:
    state = _state(families=("inter",), aliases={"inter var": "inter"}, styles=("normal",))
    aliased = screen(
        state, {"profile": "p-1", "family": "Inter Var", "weight": 400, "style": "normal", "px": 12.0}
    )
    assert aliased["codes"] == ()
    assert aliased["family"] == "inter"
    assert aliased["face"] == "inter|400|normal"
    assert aliased["bucket"] == 2
    italic = screen(
        state, {"profile": "p-1", "family": "inter", "weight": 400, "style": "italic", "px": 12.0}
    )
    assert italic["codes"] == ("unsupported-style",)
    missing = screen(
        state, {"profile": "p-1", "family": "Other Sans", "weight": 400, "style": "normal", "px": 12.0}
    )
    assert missing["codes"] == ("unknown-family",)
    snapped = screen(
        state, {"profile": "p-1", "family": "inter", "weight": 550, "style": "normal", "px": 12.0}
    )
    assert snapped["weight"] == 500
    assert face_key("Inter", 550, "NORMAL") == "inter|500|normal"


def test_face_budget_and_atomic_resolve() -> None:
    state = _state(families=("inter",), styles=("normal",))
    batch = ["p-1|inter|weight=%d|px=8" % weight for weight in (100, 200, 300, 400, 500)]
    with pytest.raises(ValueError):
        resolve(state, batch + ["bad"])
    assert state == _state(families=("inter",), styles=("normal",))
    result = resolve(state, batch)
    assert result["faces"] == (
        "inter|100|normal",
        "inter|200|normal",
        "inter|300|normal",
        "inter|400|normal",
    )
    assert result["reports"][4]["codes"] == ("face-budget",)
    assert result["state"]["requests"] == 4
    assert state == _state(families=("inter",), styles=("normal",))
    blocked = resolve(result["state"], ["p-1|inter|weight=900|px=8"])
    assert blocked["codes"] == ["no-faces"]
    assert blocked["reports"][0]["codes"] == ("face-budget",)
    repeat = resolve(result["state"], ["p-1|inter|weight=150|px=8"])
    assert repeat["codes"] == []
    assert repeat["state"]["faces"]["inter|100|normal"] == 2
    assert summary(repeat["state"]) == {
        "families": 1,
        "aliases": 0,
        "faces": 4,
        "requests": 5,
    }