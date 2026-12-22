"""Tests for the step that decides whether a trusted head may merge without a person."""

from pathlib import Path

import pytest

from tests.harness import PR, REPO, WORKFLOW_PATH, Run, run_step, step
from tests.repos import (
    CALLER,
    CALLER_TEXT,
    DEPENDABOT,
    commit,
    dependabot_branch,
    git,
    runner_clone,
    tip,
)

_STEP = step('Decide eligibility')
_PATCH = 'version-update:semver-patch'


def _decide(
    tmp_path: Path,
    repo: Path,
    *,
    author: str = DEPENDABOT,
    update_type: str = _PATCH,
    caller: str = CALLER,
) -> Run:
    """Run the step on `repo`'s branch, fetched as the provenance step leaves it."""
    clone = runner_clone(tmp_path, repo)
    git(clone, 'fetch', '-q', 'origin', f'refs/pull/{PR}/head')
    return run_step(
        _STEP,
        tmp_path,
        env={
            'AUTHOR': author,
            'BASE_REF': 'main',
            'CALLER_REF': f'{REPO}/{caller}@refs/heads/main',
            'PIN': _STEP['env']['PIN'],
            'VERIFIED_HEAD': tip(repo),
            'UPDATE_TYPE': update_type,
            'ECOSYSTEM': 'github_actions',
        },
        cwd=clone,
    )


def test_the_pin_the_step_looks_for_is_this_workflows_path() -> None:
    """A renamed workflow would otherwise hold every pull request of every caller."""
    assert _STEP['env']['PIN'] == f'/{WORKFLOW_PATH}@'


@pytest.mark.parametrize('size', ['patch', 'minor', 'major'])
def test_a_dependabot_update_of_any_size_is_eligible(tmp_path: Path, size: str) -> None:
    """Majors merge on green CI too, as every size does."""
    repo = dependabot_branch(tmp_path)

    run = _decide(tmp_path, repo, update_type=f'version-update:semver-{size}')

    assert run.returncode == 0, run.stderr
    assert run.outputs == {'should_merge': 'true'}


@pytest.mark.parametrize('update_type', ['', 'version-update:something-new'])
def test_a_dependabot_update_of_unknown_size_is_held(
    tmp_path: Path, update_type: str
) -> None:
    """Without a readable update type there is nothing to decide on."""
    run = _decide(tmp_path, dependabot_branch(tmp_path), update_type=update_type)

    assert run.returncode == 0, run.stderr
    assert run.outputs == {'should_merge': 'false'}
    assert '::warning::' in run.log


def test_another_trusted_bots_pull_request_needs_no_update_type(tmp_path: Path) -> None:
    """Only Dependabot reports one."""
    repo = dependabot_branch(tmp_path)

    run = _decide(tmp_path, repo, author='pre-commit-ci[bot]', update_type='')

    assert run.returncode == 0, run.stderr
    assert run.outputs == {'should_merge': 'true'}


@pytest.mark.parametrize('author', [DEPENDABOT, 'pre-commit-ci[bot]'])
def test_a_bump_of_the_callers_own_pin_is_held(tmp_path: Path, author: str) -> None:
    """The version that runs would otherwise approve its own replacement."""
    repo = dependabot_branch(tmp_path)
    commit(repo, CALLER, CALLER_TEXT.format(pin='2' * 40))

    run = _decide(tmp_path, repo, author=author)

    assert run.returncode == 0, run.stderr
    assert run.outputs == {'should_merge': 'false'}
    assert f'this changes {CALLER}, which runs this workflow; holding' in run.log


def test_deleting_the_caller_is_held(tmp_path: Path) -> None:
    """A deletion changes the file as an edit does."""
    repo = dependabot_branch(tmp_path)
    git(repo, 'rm', '-q', CALLER)
    git(repo, 'commit', '-qm', 'build: drop the caller')

    assert _decide(tmp_path, repo).outputs == {'should_merge': 'false'}


def test_a_pin_that_moved_on_main_does_not_hold_an_older_branch(tmp_path: Path) -> None:
    """The branch is compared with where it left main, not with main as it is now."""
    repo = dependabot_branch(tmp_path)
    git(repo, 'switch', '-q', 'main')
    commit(repo, CALLER, CALLER_TEXT.format(pin='2' * 40), author='michen00')
    git(repo, 'switch', '-q', 'bump')

    assert _decide(tmp_path, repo).outputs == {'should_merge': 'true'}


def test_a_caller_that_nests_this_workflow_fails(tmp_path: Path) -> None:
    """The pin is then in a file the comparison would not look at."""
    repo = dependabot_branch(tmp_path)
    git(repo, 'switch', '-q', 'main')
    nested = 'jobs:\n  x:\n    uses: ./.github/workflows/bot-automerge.yml'
    commit(repo, CALLER, nested, author='michen00')
    git(repo, 'switch', '-q', 'bump')

    run = _decide(tmp_path, repo)

    assert run.returncode != 0
    assert run.outputs == {}
    assert f'{CALLER} does not itself call' in run.log


def test_a_caller_that_main_does_not_hold_fails(tmp_path: Path) -> None:
    """A path that names no file would compare as unchanged."""
    repo = dependabot_branch(tmp_path)

    run = _decide(tmp_path, repo, caller='.github/workflows/gone.yml')

    assert run.returncode != 0
    assert run.outputs == {}
