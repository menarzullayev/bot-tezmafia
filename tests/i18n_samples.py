"""Argument sets for the t() comparison (tests/test_i18n_fluent.py and the fixture in tests/fixtures/i18n/)."""

SAMPLES: list[object] = [
    "Ali",
    "<b>Tom &amp; Jerry</b> {x} {{y}} }{",
    "🎲🔥 ✅",
    "",
    "  lead and trail  \n\n line\twith tab \n",
    "x" * 6000,
    1500,
    2.5,
    "$n \\u000A \" '",
    "⁨ ⁩ mixed\u00a0nbsp",
]
ROTATIONS = len(SAMPLES)


def arguments(names: list[str], rotation: int) -> dict[str, object]:
    """One argument set: every placeholder name gets a sample; a text without placeholders gets one unused argument."""
    if not names:
        return {"unused": SAMPLES[rotation]}
    return {name: SAMPLES[(i + rotation) % len(SAMPLES)] for i, name in enumerate(names)}
