from datetime import datetime,timezone,timedelta
import pytest
from app.domain.taskflow import next_status,validate_task_fields,submission_errors,is_overdue

def test_ac03_requires_owner_deadline_and_acceptance_definition():
    assert validate_task_fields(owner_id='employee',team_id=None,due_at=datetime.now(timezone.utc),no_deadline_reason=None,acceptance_items=['Review'])==[]
    assert set(validate_task_fields(owner_id=None,team_id=None,due_at=None,no_deadline_reason=None,acceptance_items=[]))=={'owner_or_team_required','deadline_or_reason_required','acceptance_criteria_required'}

def test_ac04_submission_is_blocked_without_required_evidence():
    assert submission_errors(evidence_required=True,evidence_count=0,checklist_total=1,checklist_met=1)==['required_evidence_missing']
    assert submission_errors(evidence_required=True,evidence_count=1,checklist_total=1,checklist_met=0)==['acceptance_criteria_incomplete']
    assert submission_errors(evidence_required=True,evidence_count=1,checklist_total=1,checklist_met=1)==[]

def test_ac05_review_changes_and_acceptance_are_distinct_transitions():
    assert next_status('submitted_for_review','request_changes')=='changes_requested'
    assert next_status('changes_requested','submit')=='submitted_for_review'
    assert next_status('submitted_for_review','accept')=='accepted_completed'
    assert next_status('accepted_completed','request_changes') is None

def test_overdue_is_derived_and_terminal_tasks_are_excluded():
    now=datetime(2026,12,14,tzinfo=timezone.utc); due=now-timedelta(seconds=1)
    assert is_overdue(due,'in_progress',now)
    assert not is_overdue(due,'accepted_completed',now)
    assert not is_overdue(due,'cancelled',now)
