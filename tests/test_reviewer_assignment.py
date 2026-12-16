from uuid import uuid4

import pytest
from pydantic import ValidationError

from app.api.schemas import ReviewerAssignmentRequest


def test_reviewer_assignment_accepts_reviewer_uuid():
    reviewer_id = uuid4()
    payload = ReviewerAssignmentRequest(reviewer_key_id=reviewer_id)
    assert payload.reviewer_key_id == reviewer_id


def test_reviewer_assignment_accepts_unassignment():
    payload = ReviewerAssignmentRequest(reviewer_key_id=None)
    assert payload.reviewer_key_id is None


def test_reviewer_assignment_rejects_unknown_fields():
    with pytest.raises(ValidationError):
        ReviewerAssignmentRequest(reviewer_key_id=uuid4(), tenant_id="tenant-b")
