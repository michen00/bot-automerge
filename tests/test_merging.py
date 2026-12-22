"""Tests for the steps that approve and merge, and that turn auto-merge off."""

from pathlib import Path

import pytest

from tests.harness import (
    APP_TOKEN,
    DEFAULT_TOKEN,
    KILL_SWITCH,
    Run,
    State,
    run_step,
    step,
)

_MERGE = step('Re-check the kill switch, then approve and merge')
_CLEANUP = step('Disarm auto-merge unless this run armed it')
_DISARM = step('Disarm auto-merge', 'disarm')
_HEAD = 'a' * 40
_OFF = 'view autoMergeRequest'


def _merge(
    tmp_path: Path,
    state: State | None = None,
    *,
    waited: bool = False,
    head: str = _HEAD,
) -> Run:
    """Run the approve-and-merge step with an App token minted."""
    return run_step(
        _MERGE,
        tmp_path,
        state,
        env={
            'MERGE_TOKEN': APP_TOKEN,
            'VERIFIED_HEAD': head,
            'WAITED': str(waited).lower(),
        },
    )


@pytest.mark.parametrize('waited', [False, True], ids=['arm', 'merge'])
def test_it_approves_as_github_actions_and_merges_as_the_app(
    tmp_path: Path, *, waited: bool
) -> None:
    """Both calls name the verified head, so neither can land on a later push."""
    run = _merge(tmp_path, waited=waited)
    approval = run.call('approve')
    merge = run.call('merge' if waited else 'arm')

    assert run.returncode == 0, run.stderr
    assert run.names[-2:] == ['approve', merge['name']]
    assert approval['token'] == DEFAULT_TOKEN
    assert {'event=APPROVE', f'commit_id={_HEAD}'} <= set(approval['args'])
    assert merge['token'] == APP_TOKEN
    assert '--squash' in merge['args']
    assert merge['args'][merge['args'].index('--match-head-commit') + 1] == _HEAD


def test_only_arming_reports_that_auto_merge_is_on(tmp_path: Path) -> None:
    """The last step reads `armed`, and a direct merge leaves nothing to turn off."""
    (tmp_path / 'arm').mkdir()
    (tmp_path / 'merge').mkdir()

    assert _merge(tmp_path / 'arm').outputs == {'armed': 'true'}
    assert _merge(tmp_path / 'merge', waited=True).outputs == {}


@pytest.mark.parametrize('label', [KILL_SWITCH, 'Do Not Auto-Merge'])
def test_the_kill_switch_stops_the_approval_and_the_merge(
    tmp_path: Path, label: str
) -> None:
    """The label is read live and in any case, as GitHub compares label names."""
    run = _merge(tmp_path, State(labels=['dependencies', label]))

    assert run.returncode == 0, run.stderr
    assert run.names == ['view labels']
    assert run.outputs == {}


def test_a_label_read_that_fails_stops_the_merge(tmp_path: Path) -> None:
    """A failed read does not count as no label."""
    run = _merge(tmp_path, State(fail={'view labels': 1}))

    assert run.returncode != 0
    assert run.names == ['view labels']


def test_a_missing_head_stops_the_merge(tmp_path: Path) -> None:
    """Without a commit to name, an approval would cover whatever the head is."""
    run = _merge(tmp_path, head='')

    assert run.returncode != 0
    assert run.names == []


def test_an_approved_pull_request_is_not_approved_again(tmp_path: Path) -> None:
    """A second approval would only add noise."""
    run = _merge(tmp_path, State(reviewDecision='APPROVED'))

    assert run.returncode == 0, run.stderr
    assert 'approve' not in run.names
    assert run.state['armed'] is True


def test_a_refused_approval_still_arms(tmp_path: Path) -> None:
    """Auto-merge then waits for a person's review."""
    run = _merge(tmp_path, State(fail={'approve': 1}))

    assert run.returncode == 0, run.stderr
    assert '::warning::approval refused' in run.log
    assert run.state['armed'] is True


def test_a_refused_arming_does_not_report_auto_merge_on(tmp_path: Path) -> None:
    """The last step then turns off whatever an earlier run armed."""
    run = _merge(tmp_path, State(fail={'arm': 1}))

    assert run.returncode != 0
    assert run.outputs == {}


def _cleanup(
    tmp_path: Path, state: State, *, armed_here: bool, held: bool = False
) -> Run:
    """Run the job's last step."""
    return run_step(
        _CLEANUP,
        tmp_path,
        state,
        env={
            'ARMED_HERE': 'true' if armed_here else '',
            'HELD': str(held).lower(),
        },
    )


def test_what_this_run_armed_stays_on_without_the_kill_switch(tmp_path: Path) -> None:
    """The labels are read live, and nothing else is called."""
    state = State(labels=['dependencies'], armed=True)

    run = _cleanup(tmp_path, state, armed_here=True)

    assert run.returncode == 0, run.stderr
    assert run.names == ['view labels']
    assert run.state['armed'] is True


@pytest.mark.parametrize(
    ('state', 'reason'),
    [
        (State(armed=True, labels=['Do Not Auto-Merge']), f'{KILL_SWITCH} is set'),
        (
            State(armed=True, fail={'view labels': 1}),
            'the labels could not be read after arming',
        ),
    ],
    ids=['labeled', 'unreadable'],
)
def test_a_kill_switch_found_after_arming_disarms(
    tmp_path: Path, state: State, reason: str
) -> None:
    """A label applied as this run armed may have found nothing to disarm yet."""
    run = _cleanup(tmp_path, state, armed_here=True)

    assert run.returncode == 0, run.stderr
    assert run.names == ['view labels', _OFF, 'disable', _OFF]
    assert run.state['armed'] is False
    assert f'::warning::auto-merge disarmed: {reason}.' in run.log


def test_a_run_that_armed_nothing_disarms_an_earlier_arm(tmp_path: Path) -> None:
    """The step succeeds only once a read after the disable finds auto-merge off."""
    run = _cleanup(tmp_path, State(armed=True), armed_here=False)

    assert run.returncode == 0, run.stderr
    assert run.names == [_OFF, 'disable', _OFF]
    assert run.state['armed'] is False


@pytest.mark.parametrize(
    ('held', 'by_a_person', 'stays_on'),
    [(True, True, True), (True, False, False), (False, True, False)],
    ids=['held-person', 'held-app', 'untrusted-person'],
)
def test_only_a_person_keeps_auto_merge_on_for_a_held_head(
    tmp_path: Path, *, held: bool, by_a_person: bool, stays_on: bool
) -> None:
    """An earlier run may have armed a push that was eligible, and this one is not."""
    state = State(armed=True, armed_by_a_person=by_a_person)

    run = _cleanup(tmp_path, state, armed_here=False, held=held)

    assert run.returncode == 0, run.stderr
    assert run.state['armed'] is stays_on


def test_a_pull_request_that_is_not_armed_is_only_read(tmp_path: Path) -> None:
    """Nothing is disabled, and nothing is reported, when auto-merge is already off."""
    run = _cleanup(tmp_path, State(), armed_here=False)

    assert run.returncode == 0, run.stderr
    assert run.names == [_OFF]
    assert '::warning::' not in run.log


def _run_off_switch(which: str, tmp_path: Path, state: State) -> Run:
    """Run the last step, or the disarm job's step, on an armed pull request."""
    if which == 'cleanup':
        return _cleanup(tmp_path, state, armed_here=False)
    return run_step(_DISARM, tmp_path, state)


@pytest.mark.parametrize('which', ['cleanup', 'disarm'])
@pytest.mark.parametrize('call', [_OFF, 'disable'])
def test_one_failed_call_does_not_leave_auto_merge_on(
    tmp_path: Path, which: str, call: str
) -> None:
    """An unreadable state counts as on, and a refused disable is tried again."""
    run = _run_off_switch(which, tmp_path, State(armed=True, fail={call: 1}))

    assert run.returncode == 0, run.stderr
    assert run.names[-1] == _OFF
    assert run.state['armed'] is False


@pytest.mark.parametrize('which', ['cleanup', 'disarm'])
@pytest.mark.parametrize('call', [_OFF, 'disable'])
def test_auto_merge_that_cannot_be_confirmed_off_fails(
    tmp_path: Path, which: str, call: str
) -> None:
    """After three disables the step fails rather than leave auto-merge on silently."""
    run = _run_off_switch(which, tmp_path, State(armed=True, fail={call: 99}))

    assert run.returncode == 1
    assert run.names.count('disable') == 3
    assert '::error::could not confirm auto-merge is off' in run.log


@pytest.mark.parametrize('state', ['CLOSED', 'MERGED'])
def test_a_label_on_a_finished_pull_request_does_nothing(
    tmp_path: Path, state: str
) -> None:
    """There is no auto-merge left to turn off."""
    run = run_step(_DISARM, tmp_path, State(state=state))

    assert run.returncode == 0, run.stderr
    assert run.names == ['view state']


def test_an_unreadable_state_still_disarms(tmp_path: Path) -> None:
    """Only a confirmed close or merge ends the disarm early."""
    run = run_step(_DISARM, tmp_path, State(armed=True, fail={'view state': 1}))

    assert run.returncode == 0, run.stderr
    assert run.state['armed'] is False
