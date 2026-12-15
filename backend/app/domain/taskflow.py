"""Pure task workflow rules shared by API handlers and acceptance tests."""
from datetime import datetime,timezone

TRANSITIONS={
    'draft':{'assign':'assigned','cancel':'cancelled'},
    'assigned':{'start':'in_progress','cancel':'cancelled'},
    'in_progress':{'block':'blocked','submit':'submitted_for_review','cancel':'cancelled'},
    'blocked':{'unblock':'in_progress','cancel':'cancelled'},
    'changes_requested':{'submit':'submitted_for_review','start':'in_progress','cancel':'cancelled'},
    'submitted_for_review':{'request_changes':'changes_requested','accept':'accepted_completed'},
}

def next_status(status:str,action:str)->str|None:
    return TRANSITIONS.get(status,{}).get(action)

def validate_task_fields(*,owner_id:str|None,team_id:str|None,due_at,no_deadline_reason:str|None,acceptance_items:list[str])->list[str]:
    errors=[]
    if not owner_id and not team_id: errors.append('owner_or_team_required')
    if due_at is None and not (no_deadline_reason or '').strip(): errors.append('deadline_or_reason_required')
    if not any((x or '').strip() for x in acceptance_items): errors.append('acceptance_criteria_required')
    return errors

def submission_errors(*,evidence_required:bool,evidence_count:int,checklist_total:int,checklist_met:int)->list[str]:
    errors=[]
    if evidence_required and evidence_count==0: errors.append('required_evidence_missing')
    if checklist_total==0 or checklist_met<checklist_total: errors.append('acceptance_criteria_incomplete')
    return errors

def is_overdue(due_at,status:str,now:datetime|None=None)->bool:
    return due_at is not None and due_at<(now or datetime.now(timezone.utc)) and status not in ('accepted_completed','cancelled')
