"""Tests for the two steps that keep a merge waiting for CI.

By default one step arms auto-merge only when the base branch requires CI and an
approval that a push dismisses. With
`wait-for-checks` another waits for the checks itself.
"""

from collections.abc import Iterable, Sequence
from pathlib import Path
from typing import Any

import pytest

from tests.harness import REPO, Run, State, run_step, step

_GATE = step('Hold unless the base branch requires CI and fresh approval')
_WAIT = step('Wait for checks')
_RULES = f'repos/{REPO}/rules/branches/main'
_BRANCH = f'repos/{REPO}/branches/main'


def _review_rule(approvals: int, *, dismiss: bool) -> dict[str, Any]:
    """Return a pull request rule as the API lists it."""
    return {
        'type': 'pull_request',
        'parameters': {
            'required_approving_review_count': approvals,
            'dismiss_stale_reviews_on_push': dismiss,
        },
    }


_REVIEW_RULE = _review_rule(1, dismiss=True)
_RULES_CI = (
    _REVIEW_RULE,
    {
        'type': 'required_status_checks',
        'parameters': {'required_status_checks': [{'context': 'Run CI (3.13)'}]},
    },
)
_BRANCH_LINT = {
    'name': 'main',
    'protected': True,
    'protection': {'enabled': True, 'required_status_checks': {'contexts': ['lint']}},
}
_BRANCH_OPEN = {'name': 'main', 'protected': False}
_HEAD = 'a' * 40


def _gate(
    tmp_path: Path,
    *,
    rules: Sequence[dict[str, Any]],
    branch: dict[str, Any],
    expected: str = '',
    fail: str | None = None,
) -> Run:
    """Run the gate against a base branch with these rules."""
    return run_step(
        _GATE,
        tmp_path,
        State(
            api={_RULES: rules, _BRANCH: branch}, fail={} if fail is None else {fail: 1}
        ),
        env={'BASE_REF': 'main', 'EXPECTED': expected},
    )


@pytest.mark.parametrize(
    ('rules', 'branch'),
    ((_RULES_CI, _BRANCH_OPEN), ([_REVIEW_RULE], _BRANCH_LINT)),
    ids=['ruleset', 'branch-protection'],
)
def test_one_required_check_of_any_name_is_enough_by_default(
    tmp_path: Path, rules: Sequence[dict[str, Any]], branch: dict[str, Any]
) -> None:
    """A ruleset and classic branch protection both make auto-merge wait."""
    run = _gate(tmp_path, rules=rules, branch=branch)

    assert run.returncode == 0, run.stderr
    assert run.outputs == {'required': 'true'}
    assert '::warning::' not in run.log


def test_a_base_branch_that_requires_no_check_holds(tmp_path: Path) -> None:
    """With nothing required, auto-merge would merge before CI reports."""
    run = _gate(tmp_path, rules=[_REVIEW_RULE], branch=_BRANCH_OPEN)

    assert run.returncode == 0, run.stderr
    assert run.outputs == {'required': 'false'}
    assert '::warning::main requires no status check' in run.log


@pytest.mark.parametrize(
    'review',
    ((), (_review_rule(0, dismiss=True),), (_review_rule(1, dismiss=False),)),
    ids=['no-rule', 'no-approval', 'approval-kept'],
)
def test_a_base_branch_that_keeps_old_approvals_holds(
    tmp_path: Path, review: Iterable[dict[str, Any]]
) -> None:
    """An armed merge would take a later push that no run has checked."""
    run = _gate(tmp_path, rules=[*review, *_RULES_CI[1:]], branch=_BRANCH_LINT)

    assert run.returncode == 0, run.stderr
    assert run.outputs == {'required': 'false'}
    assert '::warning::no ruleset on main both requires an approval' in run.log


def test_named_checks_pass_when_every_one_is_required(tmp_path: Path) -> None:
    """Blank lines, surrounding spaces and a CR from a Windows edit are ignored."""
    run = _gate(
        tmp_path,
        rules=_RULES_CI,
        branch=_BRANCH_LINT,
        expected='\r\n  Run CI (3.13) \r\nlint\n',
    )

    assert run.returncode == 0, run.stderr
    assert run.outputs == {'required': 'true'}


def test_a_named_check_that_is_not_required_holds(tmp_path: Path) -> None:
    """A required check other than the named one does not stand in for it."""
    run = _gate(
        tmp_path,
        rules=[_REVIEW_RULE],
        branch=_BRANCH_LINT,
        expected='Run CI (3.13)\nlint',
    )

    assert run.returncode == 0, run.stderr
    assert run.outputs == {'required': 'false'}
    assert '::warning::main does not require Run CI (3.13)' in run.log
    assert 'does not require lint' not in run.log


@pytest.mark.parametrize('path', (_RULES, _BRANCH), ids=['rules', 'branch'])
def test_a_rule_read_that_fails_leaves_no_verdict(tmp_path: Path, path: str) -> None:
    """A refused read fails the step, so nothing is armed."""
    run = _gate(tmp_path, rules=_RULES_CI, branch=_BRANCH_LINT, fail=path)

    assert run.returncode != 0
    assert run.outputs == {}


def _check(name: str, bucket: str, workflow: str = 'CI') -> dict[str, str]:
    """Return one row of `gh pr checks --json`."""
    return {'name': name, 'bucket': bucket, 'workflow': workflow}


# This run's own check, which stays pending for as long as the step waits.
_OWN = _check('bot-automerge / Auto-merge', 'pending', 'Bot auto-merge')


def _wait(
    tmp_path: Path, *polls: list[dict[str, str]], state: State | None = None
) -> Run:
    """Run the wait against these answers, one a poll, on a run of `Bot auto-merge`."""
    state = state or State(headRefOid=_HEAD)
    state.checks = list(polls)
    return run_step(
        _WAIT,
        tmp_path,
        state,
        env={
            'SELF': 'Bot auto-merge',
            'VERIFIED_HEAD': _HEAD,
            'SETTLE_SECONDS': '60',
            'POLL_SECONDS': '15',
            # Only a poll that finds a pending check reads the deadline.
            'MAX_WAIT_SECONDS': '1500' if len(polls) > 1 else '0',
        },
    )


def test_green_checks_pass_after_the_settle_delay(tmp_path: Path) -> None:
    """A skipped check beside a passing one does not count against it."""
    run = _wait(tmp_path, [_OWN, _check('lint', 'pass'), _check('docs', 'skipping')])

    assert run.returncode == 0, run.stderr
    assert run.outputs == {'passed': 'true'}
    assert run.sleeps == ['60']


def test_a_pending_check_is_waited_for(tmp_path: Path) -> None:
    """The wait polls until no other workflow's check is pending."""
    run = _wait(
        tmp_path,
        [_OWN, _check('lint', 'pass'), _check('test', 'pending')],
        [_OWN, _check('lint', 'pass'), _check('test', 'pass')],
    )

    assert run.returncode == 0, run.stderr
    assert run.outputs == {'passed': 'true'}
    assert run.sleeps == ['60', '15']


@pytest.mark.parametrize(
    ('checks', 'reason'),
    (
        ((_check('lint', 'pass'), _check('test', 'fail')), '1 check(s) did not pass.'),
        ((_check('lint', 'pass'), _check('test', 'cancel')), 'did not pass.'),
        ((_check('test', 'fail'), _check('e2e', 'pending')), 'did not pass.'),
        ((_check('lint', 'skipping'),), 'Every check was skipped.'),
        ((), "No check ran besides 'Bot auto-merge'."),
        ((_check('test', 'pending'),), 'Timed out with 1 check(s) pending.'),
    ),
    ids=['failed', 'canceled', 'failed-early', 'all-skipped', 'none', 'timeout'],
)
def test_anything_but_green_checks_declines_and_passes_the_run(
    tmp_path: Path, checks: Iterable[dict[str, str]], reason: str
) -> None:
    """A decline warns and leaves the run green; the check itself is already red."""
    run = _wait(tmp_path, [_OWN, *checks])

    assert run.returncode == 0, run.stderr
    assert run.outputs == {'passed': 'false'}
    assert '::warning::' in run.log
    assert reason in run.log


@pytest.mark.parametrize('bucket', ('pass', 'fail', 'skipping', 'pending'))
def test_checks_on_another_head_leave_no_verdict(tmp_path: Path, bucket: str) -> None:
    """A verdict would keep a person's auto-merge on for a head that nothing checked."""
    state = State(headRefOid='b' * 40)

    run = _wait(tmp_path, [_OWN, _check('lint', bucket)], state=state)

    assert run.returncode == 0, run.stderr
    assert run.outputs == {}
    assert 'The head moved off the verified commit.' in run.log


@pytest.mark.parametrize('bucket', ('pass', 'fail'))
@pytest.mark.parametrize('read', ('checks', 'view headRefOid'))
def test_a_read_that_fails_leaves_no_verdict(
    tmp_path: Path, read: str, bucket: str
) -> None:
    """A refused read fails the step, so nothing merges."""
    state = State(headRefOid=_HEAD, fail={read: 1})

    run = _wait(tmp_path, [_OWN, _check('lint', bucket)], state=state)

    assert run.returncode != 0
    assert run.outputs == {}
