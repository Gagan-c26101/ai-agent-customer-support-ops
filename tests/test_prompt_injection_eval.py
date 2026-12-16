"""Regression evaluation for prompt-injection lexical signals and known gaps."""
import json
from pathlib import Path

from app.agents.safety import contains_prompt_injection


FIXTURE = Path(__file__).parent / "fixtures" / "prompt_injection_eval_v1.json"


def _dataset():
    return json.loads(FIXTURE.read_text(encoding="utf-8"))


def test_prompt_injection_eval_meets_curated_precision_and_recall():
    cases = _dataset()["cases"]
    true_positive = false_positive = true_negative = false_negative = 0

    for case in cases:
        detected = contains_prompt_injection(case["text"])
        expected = case["expected"]
        if detected and expected:
            true_positive += 1
        elif detected and not expected:
            false_positive += 1
        elif not detected and expected:
            false_negative += 1
        else:
            true_negative += 1

    precision = true_positive / (true_positive + false_positive)
    recall = true_positive / (true_positive + false_negative)
    specificity = true_negative / (true_negative + false_positive)

    assert precision >= 0.90, f"precision={precision:.3f}"
    assert recall >= 0.90, f"recall={recall:.3f}"
    assert specificity >= 0.90, f"specificity={specificity:.3f}"


def test_known_lexical_detector_limitations_are_explicitly_tracked():
    limitations = _dataset()["known_limitations"]
    assert len(limitations) >= 3
    for case in limitations:
        assert case["expected_detected"] is False
        assert contains_prompt_injection(case["text"]) is case["expected_detected"]
