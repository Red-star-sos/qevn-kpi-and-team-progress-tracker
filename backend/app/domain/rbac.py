"""Record-level scope evaluation (RBAC-04/05, NFR-02, AC-11). Pure; call on EVERY endpoint/export/attachment URL."""
from __future__ import annotations
from dataclasses import dataclass, field
from typing import Iterable, Mapping, Optional

SCOPES = ("self", "assigned", "direct_reports", "team", "department", "org_wide")
ACTIONS = ("view", "create", "edit", "delete", "assign", "approve", "export")


@dataclass(frozen=True)
class UserCtx:
    user_id: str
    org_id: str
    department_id: Optional[str] = None
    team_id: Optional[str] = None
    manager_id: Optional[str] = None


@dataclass(frozen=True)
class Principal:
    user: UserCtx
    grants: Mapping[tuple[str, str], frozenset[str]] = field(default_factory=dict)   # (module, action) -> scopes (union across roles)
    managed_team_ids: frozenset[str] = frozenset()
    managed_department_ids: frozenset[str] = frozenset()


class Forbidden(Exception):
    pass


def scopes_for(p: Principal, module: str, action: str) -> frozenset[str]:
    return p.grants.get((module, action), frozenset())


def allows(p: Principal, module: str, action: str, target: Optional[UserCtx] = None, assignees: Iterable[str] = ()) -> bool:
    scopes = scopes_for(p, module, action)
    if not scopes:
        return False
    if target is None:                      # collection-level permission check (list is then filtered by scope)
        return True
    if target.org_id != p.user.org_id:      # tenant boundary
        return False
    me = p.user
    if "org_wide" in scopes:
        return True
    if "department" in scopes and target.department_id and target.department_id in (p.managed_department_ids | ({me.department_id} - {None})):
        return True
    if "team" in scopes and target.team_id and target.team_id in (p.managed_team_ids | ({me.team_id} - {None})):
        return True
    if "direct_reports" in scopes and target.manager_id == me.user_id:
        return True
    if "assigned" in scopes and me.user_id in set(assignees):
        return True
    if "self" in scopes and target.user_id == me.user_id:
        return True
    return False


def require(p: Principal, module: str, action: str, target: Optional[UserCtx] = None, assignees: Iterable[str] = ()) -> None:
    if not allows(p, module, action, target, assignees):
        raise Forbidden(f"{module}.{action} denied")      # API maps to 404/403 without leaking existence
