import json
from pathlib import Path

from app.agents.assessment import deterministic_assessment
from app.agents.nodes import route_for_review


DATASET = Path(__file__).parent / "fixtures" / "agent_eval_v1.json"


def test_versioned_agent_evaluation_corpus():
    dataset = json.loads(DATASET.read_text())
    cases = dataset["cases"]
    correct = 0
    true_positive = false_positive = false_negative = 0

    for case in cases:
        assessment = deterministic_assessment(case["message"])
        predicted_review = route_for_review({
            "issue_type": assessment.issue_type,
            "priority": assessment.priority,
            "transaction": {},
        }) == "human_review"
        correct += assessment.issue_type == case["issue_type"]
        true_positive += predicted_review and case["needs_review"]
        false_positive += predicted_review and not case["needs_review"]
        false_negative += not predicted_review and case["needs_review"]

    accuracy = correct / len(cases)
    precision = true_positive / (true_positive + false_positive) if true_positive + false_positive else 0
    recall = true_positive / (true_positive + false_negative) if true_positive + false_negative else 0

    assert accuracy >= 0.90, f"classification accuracy={accuracy:.3f}"
    assert precision >= 0.90, f"escalation precision={precision:.3f}"
    assert recall >= 0.90, f"escalation recall={recall:.3f}"
