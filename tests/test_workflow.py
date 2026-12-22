"""Tests for what the workflow declares: who it runs for, what it may do, and when.

Each pins a property that a later edit could remove without any other test failing.
"""

import re
from pathlib import Path
from typing import Any

import pytest

from tests.harness import (
    KILL_SWITCH,
    ROOT,
    WORKFLOW,
    WORKFLOW_PATH,
    Run,
    flat,
    load_yaml,
    readme_callers,
    run_step,
    step,
    steps,
)

_WORKFLOWS = sorted((ROOT / '.github' / 'workflows').glob('*.y*ml'))
_JOB = WORKFLOW['jobs']['automerge']
_CHECK = step('Check how this workflow was called')
_ALL_STEPS = [*steps('automerge'), *steps('disarm')]


def _call(tmp_path: Path, **inputs: str) -> Run:
    """Run the step that checks the caller's event and inputs."""
    env = {
        'EVENT': 'pull_request_target',
        'TRUSTED_BOTS': '["dependabot[bot]", "pre-commit-ci[bot]"]',
        'REQUIRED_CHECKS': '',
        'WAIT': 'false',
        'KILL_SWITCH': KILL_SWITCH,
    } | inputs
    declared = {**_CHECK, 'env': {**_CHECK['env'], 'KILL_SWITCH': ''}}
    return run_step(declared, tmp_path, env=env)


@pytest.mark.parametrize(
    'inputs',
    [{}, {'REQUIRED_CHECKS': 'lint'}, {'WAIT': 'true'}, {'TRUSTED_BOTS': '[]'}],
    ids=['default', 'required-checks', 'wait-for-checks', 'no-bots'],
)
def test_a_well_formed_call_passes(tmp_path: Path, inputs: dict[str, str]) -> None:
    """Each documented way to call the workflow is accepted."""
    run = _call(tmp_path, **inputs)

    assert run.returncode == 0, run.log


@pytest.mark.parametrize(
    ('inputs', 'reason'),
    [
        ({'EVENT': 'pull_request'}, 'call this workflow on pull_request_target'),
        ({'TRUSTED_BOTS': '"dependabot[bot]"'}, 'trusted-bots must be a JSON array'),
        ({'TRUSTED_BOTS': '{"a": "dependabot[bot]"}'}, 'must be a JSON array'),
        ({'TRUSTED_BOTS': '["michen00"]'}, 'trusted-bots must be a JSON array'),
        ({'TRUSTED_BOTS': 'dependabot[bot]'}, 'trusted-bots must be a JSON array'),
        ({'KILL_SWITCH': ' '}, 'kill-switch-label must not be empty'),
        ({'WAIT': 'true', 'REQUIRED_CHECKS': 'lint'}, 'not both'),
    ],
    ids=['event', 'string', 'object', 'person', 'not-json', 'no-label', 'both-modes'],
)
def test_a_malformed_call_fails(
    tmp_path: Path, inputs: dict[str, str], reason: str
) -> None:
    """Each mistake that would weaken a guard fails the run instead."""
    run = _call(tmp_path, **inputs)

    assert run.returncode == 1
    assert reason in run.log


def test_the_call_is_checked_first() -> None:
    """No credential is read before the call is known to be sound."""
    assert steps()[0] == _CHECK


def test_automerge_runs_only_for_a_trusted_bots_open_same_repository_branch() -> None:
    """The author decides, not `github.actor`, who is whoever caused the event."""
    assert flat(_JOB['if']) == (
        "github.event.pull_request.state == 'open' && "
        'github.event.pull_request.head.repo.full_name == github.repository && '
        'contains(fromJSON(inputs.trusted-bots), '
        'github.event.pull_request.user.login) && '
        '!contains(github.event.pull_request.labels.*.name, inputs.kill-switch-label)'
    )


def test_the_kill_switch_reaches_every_pull_request() -> None:
    """The disarm job tests nothing but the label."""
    assert flat(WORKFLOW['jobs']['disarm']['if']) == (
        "github.event.action == 'labeled' && "
        'github.event.label.name == inputs.kill-switch-label'
    )


def test_no_run_can_cancel_a_disarm() -> None:
    """Workflow-level concurrency would let an automerge run cancel a disarm job."""
    automerge = _JOB['concurrency']
    disarm = WORKFLOW['jobs']['disarm']['concurrency']

    assert 'concurrency' not in WORKFLOW
    assert automerge['cancel-in-progress'] == 'true'
    assert disarm['cancel-in-progress'] == 'false'
    assert automerge['group'] != disarm['group']


def test_each_step_waits_for_the_verdict_before_it() -> None:
    """A verdict that was never written, as after a failed step, stops the chain."""
    names = [candidate['name'] for candidate in steps()]
    chain = {
        'Decide eligibility': "steps.provenance.outputs.trusted == 'true'",
        'Hold unless the base branch requires CI and fresh approval': (
            "steps.eligible.outputs.should_merge == 'true' && !inputs.wait-for-checks"
        ),
        'Wait for checks': (
            "steps.eligible.outputs.should_merge == 'true' && inputs.wait-for-checks"
        ),
        'Re-check the kill switch, then approve and merge': (
            "steps.base-rules.outputs.required == 'true' || "
            "steps.checks.outputs.passed == 'true'"
        ),
    }

    assert [name for name in names if name in chain] == list(chain)
    assert {name: flat(step(name)['if']) for name in chain} == chain


def test_the_last_step_runs_unless_this_run_held_a_trusted_head() -> None:
    """On `always()`, a run that failed or was canceled before its verdict disarms too.

    A held update stays as it is, since a person may have armed it.
    """
    last = steps()[-1]

    assert last['name'] == 'Disarm auto-merge unless this run armed it'
    assert last['if'] == 'always()'
    assert flat(last['env']['HELD']) == (
        "${{ steps.provenance.outputs.trusted == 'true' && "
        "(steps.eligible.outputs.should_merge == 'false' || "
        "steps.base-rules.outputs.required == 'false' || "
        "steps.checks.outputs.passed == 'false') }}"
    )


def test_only_the_token_action_receives_the_app_key() -> None:
    """Besides that action's input, the workflow asks only whether the key is set."""
    key = '${{ secrets.app-private-key }}'
    [receiver] = [candidate for candidate in _ALL_STEPS if key in str(candidate)]
    source = WORKFLOW_PATH.read_text(encoding='utf-8')

    assert re.findall(r'\$\{\{[^}]*\bsecrets\b[^}]*\}\}', source) == [
        "${{ secrets.app-private-key != '' }}",
        key,
    ]
    assert receiver['uses'].startswith('actions/create-github-app-token@')
    assert receiver['with']['private-key'] == key


@pytest.mark.parametrize(
    ('client_id', 'key_set', 'available'),
    [('Iv1', 'true', 'true'), ('Iv1', 'false', 'false'), ('', 'true', 'false')],
    ids=['both', 'no-key', 'no-client-id'],
)
def test_the_app_needs_its_client_id_and_its_key(
    tmp_path: Path, client_id: str, key_set: str, available: str
) -> None:
    """With either one missing, the merge falls back to the default token."""
    detect = step('Detect App credentials')
    run = run_step(
        detect,
        tmp_path,
        env={'APP_CLIENT_ID_VALUE': client_id, 'APP_KEY_SET': key_set},
    )

    assert detect['env']['APP_KEY_SET'] == "${{ secrets.app-private-key != '' }}"
    assert run.returncode == 0, run.stderr
    assert run.outputs == {'available': available}


def test_the_approval_is_github_actions_and_the_merge_is_the_apps() -> None:
    """Under last-push approval, an App that caught the branch up could not approve."""
    app_or_default = '${{ steps.app-token.outputs.token || github.token }}'
    merge = step('Re-check the kill switch, then approve and merge')

    assert merge['env']['GH_TOKEN'] == '${{ github.token }}'  # noqa: S105 -- no secret
    assert merge['env']['MERGE_TOKEN'] == app_or_default
    assert steps()[-1]['env']['GH_TOKEN'] == app_or_default


def test_nothing_from_the_pull_request_is_checked_out() -> None:
    """The one checkout is of the default branch, and no step runs a local action."""
    uses = [candidate['uses'] for candidate in _ALL_STEPS if 'uses' in candidate]
    [checkout] = [
        candidate
        for candidate in _ALL_STEPS
        if candidate.get('uses', '').startswith('actions/checkout@')
    ]

    assert checkout['with']['ref'] == '${{ github.event.repository.default_branch }}'
    assert not [action for action in uses if action.startswith('./')]


def test_no_script_checks_out_the_pull_request() -> None:
    """The scripts use only the `git` and `gh` commands listed here.

    Add one only if it cannot write the pull request's files to disk.
    """
    scripts = '\n'.join(candidate.get('run', '') for candidate in _ALL_STEPS)
    code = re.sub(r'^\s*#.*$', '', scripts, flags=re.MULTILINE)

    assert set(re.findall(r'\bgit(?:\s+-\S+)*\s+(\S+)', code)) == {
        'cat-file',
        'diff',
        'fetch',
        'merge-base',
        'merge-tree',
        'rev-list',
        'rev-parse',
        'show',
    }
    assert set(re.findall(r'\bgh\s+(?:pr\s+)?(\S+)', code)) == {
        'api',
        'checks',
        'merge',
        'view',
    }


def test_the_wait_fits_in_the_jobs_timeout() -> None:
    """A job killed at its timeout merges nothing and reports nothing."""
    wait = step('Wait for checks')['env']
    longest = int(wait['SETTLE_SECONDS']) + int(wait['MAX_WAIT_SECONDS'])
    found = re.search(r'wait-for-checks && (\d+)', _JOB['timeout-minutes'])

    assert found is not None
    assert int(found[1]) * 60 >= longest + 300


@pytest.mark.parametrize('path', _WORKFLOWS, ids=lambda path: path.name)
def test_no_run_body_contains_an_expression(path: Path) -> None:
    """Actions would splice an expression into the script before the shell parses it."""
    jobs = load_yaml(path.read_text(encoding='utf-8'))['jobs'].values()
    bodies = [body.get('run', '') for job in jobs for body in job.get('steps', [])]

    assert not [body for body in bodies if '${{' in body]


@pytest.mark.parametrize('path', _WORKFLOWS, ids=lambda path: path.name)
def test_every_action_is_pinned_to_a_commit(path: Path) -> None:
    """A tag can move, and these actions run beside the App key."""
    pins = re.findall(r'uses: (\S+@.*)', path.read_text(encoding='utf-8'))
    released = r'\S+@[0-9a-f]{40} # v[\d.]+'
    own = r'michen00/bot-automerge/\S+@[0-9a-f]{40} # unreleased'

    assert not [pin for pin in pins if not re.fullmatch(f'{released}|{own}', pin)]


_CALLERS = readme_callers()


@pytest.mark.parametrize('caller', _CALLERS)
def test_a_readme_caller_grants_what_the_workflow_declares(
    caller: dict[str, Any],
) -> None:
    """GitHub does not start a called job that asks for more than its caller grants."""
    [job] = caller['jobs'].values()

    assert caller['permissions'] == {}
    assert job['permissions'] == _JOB['permissions']
    assert (
        WORKFLOW['jobs']['disarm']['permissions'].items() <= _JOB['permissions'].items()
    )


@pytest.mark.parametrize('caller', _CALLERS)
def test_a_readme_caller_uses_the_events_and_names_the_workflow_defines(
    caller: dict[str, Any],
) -> None:
    """The examples are copied, so each must be a call this workflow accepts."""
    [job] = caller['jobs'].values()
    interface = WORKFLOW['on']['workflow_call']

    assert caller['on'] == {
        'pull_request_target': {
            'types': ['opened', 'synchronize', 'reopened', 'labeled', 'unlabeled']
        }
    }
    assert 'concurrency' not in caller
    assert f'/{WORKFLOW_PATH}@' in job['uses']
    assert job.get('with', {}).keys() <= interface['inputs'].keys()
    assert job.get('secrets', {}).keys() <= interface['secrets'].keys()


def test_this_repository_calls_the_workflow_as_the_readme_shows() -> None:
    """Its own runs then test the caller that others copy, apart from the pin."""
    path = ROOT / '.github' / 'workflows' / 'self-automerge.yml'
    own = load_yaml(path.read_text(encoding='utf-8'))
    [shown] = [
        caller for caller in _CALLERS if 'secrets' in caller['jobs']['bot-automerge']
    ]
    pinned = own['jobs']['bot-automerge']['uses']
    placeholder = shown['jobs']['bot-automerge']['uses']
    own['jobs']['bot-automerge']['uses'] = placeholder

    assert pinned.partition('@')[0] == placeholder.partition('@')[0]
    assert own == shown


def test_the_readme_lists_every_input_and_secret() -> None:
    """The reference tables cover the whole interface."""
    readme = (ROOT / 'README.md').read_text(encoding='utf-8')
    interface = WORKFLOW['on']['workflow_call']

    assert _CALLERS
    for name in [*interface['inputs'], *interface['secrets']]:
        assert f'| `{name}` |' in readme, name
