"""The help topics of Ask Mizan can't go out of date unseen: every page and every button that they
name is looked up in the frontend's source."""

import re
from urllib.parse import parse_qs, urlsplit

import pytest

from mizan.ask.help import HELP, ROLE_NAMES, TOPIC_OF, Topic, may, who_may
from mizan.config import REPO_ROOT
from mizan.listing import SHEET_STATUSES
from mizan.metrics import ACTS_OF_ROLE, STEPS_OF, Step
from mizan.policy import Permission, Role

assert REPO_ROOT is not None
SOURCE = REPO_ROOT / "frontend" / "src"
WORDS = (SOURCE / "words.ts").read_text("utf-8")

# Where the buttons of each topic stand. The first is a page of its own, or one of its cards.
SCREENS = {
    Topic.UPLOAD: ["pages/Upload.tsx"],
    Topic.CHECK_VALUE: ["pages/Result.tsx", "components/Correct.tsx"],
    Topic.CLEAR: ["components/DecisionCard.tsx", "words.ts"],
    Topic.DECIDE: ["components/DecisionCard.tsx", "words.ts"],
    Topic.CONFIRM_VENDOR: ["components/VendorCard.tsx"],
    Topic.MISSING_DOCUMENT: ["pages/Upload.tsx", "words.ts"],
    Topic.EXPLAIN: ["components/Explanation.tsx"],
    Topic.EMAIL_SUPPLIER: ["components/VendorEmail.tsx"],
    Topic.ADD_ADDRESS: ["components/VendorCard.tsx", "components/Contacts.tsx"],
    Topic.CONNECT_SHEET: ["pages/Integrations.tsx", "components/TrackerCard.tsx"],
    Topic.SHEET_CONFLICT: ["components/SyncCard.tsx"],
    Topic.CHANGE_LIMITS: ["pages/Limits.tsx"],
    Topic.PASSWORD_AND_THEME: ["pages/Settings.tsx"],
}


def quoted(topic: Topic) -> list[str]:
    return [words for step in HELP[topic].steps for words in re.findall(r'"([^"]+)"', step)]


def is_shown(words: str, source: str) -> bool:
    """As the text between two tags, or as a string. Never as a part of a longer text."""
    each = re.escape(words).replace(r"\ ", r"\s+")
    return re.search(rf"(?:>\s*|\n\s*|[\"'`]){each}(?:\s*[<{{]|\s*\n|[\"'`])", source) is not None


@pytest.mark.parametrize("topic", Topic)
def test_every_quoted_button_stands_on_the_screen(topic: Topic) -> None:
    source = "\n".join((SOURCE / name).read_text("utf-8") for name in SCREENS[topic])
    assert quoted(topic)
    assert [words for words in quoted(topic) if not is_shown(words, source)] == []


def test_a_renamed_button_is_noticed() -> None:
    assert is_shown("Upload", "<Button>\n  Upload\n</Button>")
    assert not is_shown("Upload", "<Button>\n  Upload it\n</Button>")


@pytest.mark.parametrize("topic", Topic)
def test_every_page_is_a_real_one(topic: Topic) -> None:
    address = urlsplit(HELP[topic].page)
    assert f'path="{address.path}"' in (SOURCE / "App.tsx").read_text("utf-8")
    filters = parse_qs(address.query)
    assert filters.pop("type", ["invoice"]) == ["invoice"]
    known = {"step": {*Step}, "sheet": {*SHEET_STATUSES}}
    for name, [value] in filters.items():
        assert value in known[name]


@pytest.mark.parametrize("topic", Topic)
def test_every_topic_is_short(topic: Topic) -> None:
    found = HELP[topic]
    assert 1 < len(found.steps) <= 5 and found.title[-1] not in ".?!"


def test_the_help_of_a_step_is_for_who_acts() -> None:
    """Whoever's turn it is may do what the topic says."""
    for step, topic in TOPIC_OF.items():
        [role] = [
            role for role, acts in ACTS_OF_ROLE.items() if step in STEPS_OF[acts]
        ]  # fmt: skip
        assert may(role, topic), step


def test_who_may_do_it() -> None:
    assert who_may(Permission.DECIDE_HELD) == "a Finance Manager"
    assert who_may(Permission.SEND_EMAIL) == "an AP Executive or a Finance Manager"
    assert who_may(None) == "everybody"
    assert not may(Role.CLERK, Topic.DECIDE) and may(Role.ADMIN, Topic.PASSWORD_AND_THEME)


def test_the_roles_have_the_names_of_the_screens() -> None:
    for role, name in ROLE_NAMES.items():
        assert f'  {role.value}: "{name}",' in WORDS
