"""CI runs the tests in three jobs at the same time. No test file may be forgotten."""

import re
from pathlib import Path

import pytest

from tests.ci_groups import GROUPS, files_here, main, problems

CI = Path(__file__).parents[2] / ".github" / "workflows" / "ci.yml"


def test_every_test_file_is_in_exactly_one_group() -> None:
    assert problems(files_here(), GROUPS) == []


def test_a_file_in_no_group_in_two_or_gone_is_a_problem() -> None:
    groups = {"1": ("test_a.py", "test_b.py"), "2": ("test_b.py", "test_gone.py")}
    assert problems(["test_a.py", "test_b.py", "test_new.py"], groups) == [
        "test_b.py is in 2 groups",
        "test_gone.py doesn't exist",
        "test_new.py is in no group",
    ]
    assert problems(["test_a.py"], {"1": ("test_a.py", "test_a.py")}) == [
        "test_a.py is in 2 groups"
    ]


def test_ci_runs_every_group_once() -> None:
    """A group that no job runs would be forgotten just as well."""
    text = CI.read_text("utf-8")
    [matrix] = re.findall(r"^\s+group: \[(.+)\]$", text, re.MULTILINE)
    assert [each.strip(' "') for each in matrix.split(",")] == list(GROUPS)
    assert text.count("tests.ci_groups ${{ matrix.group }}") == 1


def test_the_command_prints_the_files_of_one_group(capsys: pytest.CaptureFixture[str]) -> None:
    printed = []
    for group in GROUPS:
        main([group])
        printed += capsys.readouterr().out.split()
    assert sorted(printed) == [f"tests/{name}" for name in files_here()]
    with pytest.raises(SystemExit):
        main(["9"])
