"""How to do something in Mizan. Written by us from the real screens: the AI only picks a topic.

Words in "double quotes" stand on the screen exactly like that, and tests/test_ask_help.py looks
there, so a renamed button can't leave an old name behind.
"""

from collections.abc import Mapping
from dataclasses import dataclass
from enum import StrEnum

from mizan.metrics import Step
from mizan.policy import Permission, Role, is_allowed


class Topic(StrEnum):
    UPLOAD = "upload"
    CHECK_VALUE = "check_value"
    CLEAR = "clear"
    DECIDE = "decide"
    CONFIRM_VENDOR = "confirm_vendor"
    MISSING_DOCUMENT = "missing_document"
    EXPLAIN = "explain"
    EMAIL_SUPPLIER = "email_supplier"
    ADD_ADDRESS = "add_address"
    CONNECT_SHEET = "connect_sheet"
    SHEET_CONFLICT = "sheet_conflict"
    CHANGE_LIMITS = "change_limits"
    PASSWORD_AND_THEME = "password_and_theme"  # noqa: S105 - the name of a topic


@dataclass(frozen=True)
class Help:
    title: str  # stands inside a sentence too: "Clear an invoice"
    steps: tuple[str, ...]  # at most 5
    permission: Permission | None  # null: everybody may
    page: str  # an address of the frontend
    button: str


HELP: Mapping[Topic, Help] = {
    Topic.UPLOAD: Help(
        "Upload documents",
        ('Choose the "Document type": an invoice, a purchase order or a goods receipt.',
         "Choose the files. All of them must be of this type.",
         'Press "Upload", and keep the page open until every file is uploaded.',
         "Mizan reads them and compares them by itself. That takes a minute or so."),
        Permission.UPLOAD_DOCUMENTS, "/upload", "Open Upload",
    ),
    Topic.CHECK_VALUE: Help(
        "Check a value that Mizan isn't sure of",
        ('Open the invoice, and press "See the document".',
         "Compare the marked value with the picture of the page.",
         'If it is right, press "Confirm". If it isn\'t, press "Correct", write the value and press'
         ' "Save".',
         '"Next value to check" takes you to the next one.',
         "Mizan then compares the invoice again by itself."),
        Permission.WORK_CASES, "/documents?type=invoice&step=check_values",
        "Open invoices with values to check",
    ),
    Topic.CLEAR: Help(
        "Clear an invoice that matches",
        ("Open the invoice and look at its result.",
         'Under "Your decision", choose "Clear".',
         'Press "Review and confirm", and read the question.',
         'Press "Yes, clear it". This is final.'),
        Permission.CLEAR_MATCHED, "/documents?type=invoice&step=clear",
        "Open invoices that are ready",
    ),
    Topic.DECIDE: Help(
        "Decide about an invoice that doesn't match",
        ("Open the invoice, and read the reasons and the lines.",
         'Under "Your decision", choose "Approve as invoiced", "Approve another amount", "Hold" or'
         ' "Reject".',
         "Write the reason.",
         'Press "Review and confirm", and read the question.',
         "Confirm it. A hold can be followed by another decision. Everything else is final."),
        Permission.DECIDE_HELD, "/documents?type=invoice&step=decide",
        "Open invoices that need a decision",
    ),
    Topic.CONFIRM_VENDOR: Help(
        "Confirm a new vendor",
        ("Open an invoice of this vendor.",
         'Under "Vendor", compare the name and the GSTIN with the document, and with what you know'
         " about this company.",
         'Read what stands under "You accept exactly this".',
         'Press "Confirm this vendor". Mizan then compares its invoices again.'),
        Permission.CONFIRM_VENDOR, "/documents?type=invoice&step=confirm_vendor",
        "Open vendors to confirm",
    ),
    Topic.MISSING_DOCUMENT: Help(
        "Add a missing order or goods receipt",
        ("Ask procurement for the purchase order, or the warehouse for the goods receipt.",
         'On the page "Upload documents", choose "Purchase order" or "Goods receipt".',
         'Choose the file and press "Upload".',
         "It must name the same order number as the invoice. Mizan then compares the invoice again"
         " by itself."),
        Permission.UPLOAD_DOCUMENTS, "/upload", "Open Upload",
    ),
    Topic.EXPLAIN: Help(
        "Ask the AI to explain a result",
        ("Open the invoice.",
         'Under "Explanation", press "Explain this result".',
         "Read it together with its sources. It is there to help you, and it never decides."),
        Permission.RUN_INVESTIGATION, "/documents?type=invoice&step=decide",
        "Open invoices that need a decision",
    ),
    Topic.EMAIL_SUPPLIER: Help(
        "Write to the supplier about an invoice",
        ('Open the invoice. Under "Vendor email", press "Draft an email".',
         "Read the text, and change it if you want to. Choose the address.",
         'Press "Check the email" to see exactly what will be sent.',
         'Press "Send now".'),
        Permission.SEND_EMAIL, "/documents?type=invoice&step=decide",
        "Open invoices that need a decision",
    ),
    Topic.ADD_ADDRESS: Help(
        "Add an email address to a vendor",
        ("Open an invoice of this vendor.",
         'Under "Vendor", find "Email addresses".',
         'Write the address under "Add an address". Take it from your own records, not from the'
         " invoice: a false invoice can print a false address.",
         'Press "Add".'),
        Permission.EDIT_VENDOR_CONTACTS, "/documents?type=invoice", "Open the invoices",
    ),
    Topic.CONNECT_SHEET: Help(
        "Connect the Google Sheet",
        ('Press "Connect Google", and leave every box ticked at Google.',
         'Under "Tracker", press "Choose the tracker" and choose your spreadsheet.',
         "Check that every column was found, and confirm.",
         'Press "Link the rows", so that Mizan finds the invoices that are in the sheet already.'),
        Permission.CONNECT_GOOGLE, "/integrations", "Open Integrations",
    ),
    Topic.SHEET_CONFLICT: Help(
        "Settle a conflict in the Google Sheet",
        ('Open the invoice, and look under "Google Sheet".',
         "Compare what stands in the sheet with what Mizan wanted to write.",
         'Press "Keep the tracker\'s value" or "Use Mizan\'s value".',
         'If the row was deleted, press "Leave it out" or "Add it again".'),
        Permission.CLEAR_MATCHED, "/documents?type=invoice&sheet=needs_choice",
        "Open the conflicts",
    ),
    Topic.CHANGE_LIMITS: Help(
        "Change how much an invoice may differ",
        ("Change the numbers, and write why.",
         'Press "Review the change", and compare the old numbers with the new ones.',
         'Press "Save the new limits". Mizan then compares all open invoices again.'),
        Permission.EDIT_POLICY, "/settings/limits", "Open Matching limits",
    ),
    Topic.PASSWORD_AND_THEME: Help(
        "Change your password or the theme",
        ('Under "Change password", write the present and the new one, and press "Change password".',
         'Under "Appearance", choose light or dark, or "Follow this device\'s own setting".'),
        None, "/settings", "Open Settings",
    ),
}  # fmt: skip

# What helps with an invoice whose next step is this one. The other steps need nobody.
TOPIC_OF: Mapping[Step, Topic] = {
    Step.CHECK_VALUES: Topic.CHECK_VALUE,
    Step.CLEAR: Topic.CLEAR,
    Step.MISSING_DOCUMENT: Topic.MISSING_DOCUMENT,
    Step.UNREAD: Topic.UPLOAD,
    Step.DECIDE: Topic.DECIDE,
    Step.CONFIRM_VENDOR: Topic.CONFIRM_VENDOR,
    Step.ON_HOLD: Topic.DECIDE,
}

ROLE_NAMES: Mapping[Role, str] = {  # as in the frontend's words.ts
    Role.CLERK: "AP Executive",
    Role.MANAGER: "Finance Manager",
    Role.ADMIN: "Admin",
}


def may(role: Role, topic: Topic) -> bool:
    permission = HELP[topic].permission
    return permission is None or is_allowed(role, permission)


def who_may(permission: Permission | None) -> str:
    """ "an AP Executive or a Finance Manager" """
    if permission is None:
        return "everybody"
    names = [
        ("an " if name[0] in "AEIO" else "a ") + name
        for role, name in ROLE_NAMES.items()
        if is_allowed(role, permission)
    ]
    return " or ".join(names)
