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
    UPLOAD_DOCUMENTS = "upload_documents"
    READ_RECORDS = "read_records"
    RUN_INVESTIGATION = "run_investigation"
    WORK_CASES = "work_cases"  # correct fields, assign, follow up, recommend
    CLEAR_MATCHED = "clear_matched"
    CLEAR_DUPLICATE = "clear_duplicate"
    SEND_EMAIL = "send_email"
    DECIDE_HELD = "decide_held"  # approve, hold or reject a held invoice
    CONFIRM_VENDOR = "confirm_vendor"  # accept a new vendor, or a new GSTIN for a known one
    EDIT_VENDOR_CONTACTS = "edit_vendor_contacts"  # the only addresses that an email can go to
    SKIP_RECEIPT = "skip_receipt"  # say that an order's line is a service
    MARK_BLANK_PAGE = "mark_blank_page"  # say that nothing is on an unreadable page
    EDIT_POLICY = "edit_policy"
    MANAGE_USERS = "manage_users"
    CONNECT_GOOGLE = "connect_google"
    SEE_HEALTH = "see_health"
    ASK_QUESTIONS = "ask_questions"  # Ask Mizan. It only reads what the person may read anyway


# The only permissions a client app can hold. Anything not listed needs a logged-in person,
# including permissions added later.
CLIENT_APP_PERMISSIONS = frozenset(
    {Permission.UPLOAD_DOCUMENTS, Permission.READ_RECORDS, Permission.RUN_INVESTIGATION}
)

_ALLOWED: dict[Permission, frozenset[Role]] = {
    Permission.UPLOAD_DOCUMENTS: frozenset({Role.CLERK, Role.MANAGER}),
    Permission.READ_RECORDS: frozenset({Role.CLERK, Role.MANAGER, Role.ADMIN}),
    Permission.RUN_INVESTIGATION: frozenset({Role.CLERK, Role.MANAGER}),
    Permission.WORK_CASES: frozenset({Role.CLERK, Role.MANAGER}),
    Permission.CLEAR_MATCHED: frozenset({Role.CLERK, Role.MANAGER}),
    Permission.CLEAR_DUPLICATE: frozenset({Role.CLERK, Role.MANAGER}),
    Permission.SEND_EMAIL: frozenset({Role.CLERK, Role.MANAGER}),
    Permission.DECIDE_HELD: frozenset({Role.MANAGER}),
    Permission.CONFIRM_VENDOR: frozenset({Role.MANAGER}),
    Permission.EDIT_VENDOR_CONTACTS: frozenset({Role.MANAGER}),
    Permission.SKIP_RECEIPT: frozenset({Role.MANAGER}),
    Permission.MARK_BLANK_PAGE: frozenset({Role.MANAGER}),
    Permission.EDIT_POLICY: frozenset({Role.MANAGER, Role.ADMIN}),
    Permission.MANAGE_USERS: frozenset({Role.ADMIN}),
    Permission.CONNECT_GOOGLE: frozenset({Role.ADMIN}),
    Permission.SEE_HEALTH: frozenset({Role.ADMIN}),
    Permission.ASK_QUESTIONS: frozenset({Role.CLERK, Role.MANAGER, Role.ADMIN}),
}


def is_allowed(role: Role, permission: Permission) -> bool:
    return role in _ALLOWED[permission]
