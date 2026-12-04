"""CI contract: every commit pushed to main gets a complete run of each workflow, while a
new push to a pull request replaces its stale run.

GitHub keeps at most one pending run per concurrency group and cancels it when the next
one queues, even with cancel-in-progress off. A group shared by all pushes to main left
commits merged in quick succession with cancelled runs and no result.
"""

import re
from pathlib import Path

import pytest

WORKFLOWS = sorted((Path(__file__).resolve().parents[2] / ".github" / "workflows").glob("*.yml"))
EXPRESSION = re.compile(r"\$\{\{\s*(.*?)\s*\}\}")


def _concurrency(workflow: Path) -> tuple[str, str]:
    text = workflow.read_text(encoding="utf-8")
    block = re.search(r"^concurrency:\n  group: (.+)\n  cancel-in-progress: (.+)$", text, re.M)
    assert block, f"{workflow.name} has no top-level concurrency block"
    return block.group(1), block.group(2)


def _evaluate(expression: str, context: dict):
    """The subset of GitHub expressions these files use: context paths, `||` and `== 'text'`."""
    value = None
    for operand in expression.split("||"):
        operand = operand.strip()
        if "==" in operand:
            left, right = (side.strip() for side in operand.split("=="))
            value = _evaluate(left, context) == right.strip("'")
        else:
            value = context
            for key in operand.split("."):
                value = value.get(key) if isinstance(value, dict) else None
        if value:
            return value
    return value


def _group(workflow: Path, context: dict) -> str:
    template, _ = _concurrency(workflow)
    return EXPRESSION.sub(lambda match: str(_evaluate(match.group(1), context)), template)


def _cancels_in_progress(workflow: Path, context: dict) -> bool:
    _, template = _concurrency(workflow)
    return _evaluate(EXPRESSION.fullmatch(template).group(1), context) is True


def _push_to_main(sha: str) -> dict:
    return {"github": {"workflow": "CI", "event_name": "push", "ref": "refs/heads/main",
                       "sha": sha, "event": {}}}


def _pull_request(number: int, sha: str) -> dict:
    return {"github": {"workflow": "CI", "event_name": "pull_request",
                       "ref": f"refs/pull/{number}/merge", "sha": sha,
                       "event": {"pull_request": {"number": number}}}}


def test_both_workflows_are_checked():
    assert {workflow.name for workflow in WORKFLOWS} >= {"ci.yml", "browser.yml"}


@pytest.mark.parametrize("workflow", WORKFLOWS, ids=lambda workflow: workflow.name)
def test_each_commit_pushed_to_main_keeps_its_own_run(workflow):
    first, second = _push_to_main("1" * 40), _push_to_main("2" * 40)
    assert _group(workflow, first) != _group(workflow, second)
    assert not _cancels_in_progress(workflow, first)


@pytest.mark.parametrize("workflow", WORKFLOWS, ids=lambda workflow: workflow.name)
def test_a_new_push_to_a_pull_request_replaces_its_stale_run(workflow):
    stale, fresh = _pull_request(7, "1" * 40), _pull_request(7, "2" * 40)
    assert _group(workflow, stale) == _group(workflow, fresh)
    assert _group(workflow, stale) != _group(workflow, _pull_request(8, "1" * 40))
    assert _cancels_in_progress(workflow, fresh)
