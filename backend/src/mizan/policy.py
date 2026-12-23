"""Who may do what. Source: docs/RECONCILIATION_POLICY.md section 6.

The rule "a user can't clear or approve an invoice they corrected" depends on the invoice, not
only on the role, so it is checked where decisions are made.
"""

from enum import StrEnum


class Role(StrEnum):
    CLERK = "clerk"  # AP Executive
    MANAGER = "manager"  # Finance Manager
    ADMIN = "admin"


class Permission(StrEnum):
    WORK_CASES = "work_cases"  # investigate, correct fields, assign, follow up, recommend
    CLEAR_MATCHED = "clear_matched"
    CLEAR_DUPLICATE = "clear_duplicate"
    SEND_EMAIL = "send_email"
    DECIDE_HELD = "decide_held"  # approve, hold or reject a held invoice
    EDIT_POLICY = "edit_policy"
    MANAGE_USERS = "manage_users"
    CONNECT_GOOGLE = "connect_google"


_ALLOWED: dict[Permission, frozenset[Role]] = {
    Permission.WORK_CASES: frozenset({Role.CLERK, Role.MANAGER}),
    Permission.CLEAR_MATCHED: frozenset({Role.CLERK, Role.MANAGER}),
    Permission.CLEAR_DUPLICATE: frozenset({Role.CLERK, Role.MANAGER}),
    Permission.SEND_EMAIL: frozenset({Role.CLERK, Role.MANAGER}),
    Permission.DECIDE_HELD: frozenset({Role.MANAGER}),
    Permission.EDIT_POLICY: frozenset({Role.MANAGER, Role.ADMIN}),
    Permission.MANAGE_USERS: frozenset({Role.ADMIN}),
    Permission.CONNECT_GOOGLE: frozenset({Role.ADMIN}),
}


def is_allowed(role: Role, permission: Permission) -> bool:
    return role in _ALLOWED[permission]
