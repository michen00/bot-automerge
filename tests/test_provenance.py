"""Tests for the step that decides whether every commit can be trusted.

The step runs in a clone of origin's main, with the branch as the pull request's head,
so its fetch and `git merge-tree` are real. The fake `gh` lists the branch's real
commits in the API's shape, by default each created by GitHub.
"""

import subprocess
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import pytest

from tests.harness import PR, REPO, Run, State, run_step, step
from tests.repos import DEPENDABOT, commit, dependabot_branch, git, runner_clone, tip

_STEP = step('Verify every commit was created by GitHub')
_ADMIN = 'michen00'
_NON_ADMIN = 'contributor'
_FLAKY = 'flaky-lookup'
# An App's login, as a catch-up push reports its sender.
_APP = 'catch-up-app[bot]'
# Stands for an author GitHub cannot name.
_NO_ACCOUNT = 'no-account'
_ZERO = '0' * 40
_NOT_CLEAN = 'which is not a clean merge of two parents; holding.'
_HELD_MERGE = "is neither a clean merge of two parents nor an admin's; holding."


def _created(after: str, pusher: str = DEPENDABOT) -> dict[str, Any]:
    """Return the push-history record of `pusher` creating the branch at `after`."""
    return _pushed(pusher, _ZERO, after, change='branch_creation')


def _pushed(
    pusher: str, before: str, after: str, change: str = 'push'
) -> dict[str, Any]:
    """Return the push-history record of `pusher` moving the branch to `after`."""
    return {
        'activity_type': change,
        'actor': {'login': pusher},
        'before': before,
        'after': after,
    }


def _listed(repo: Path) -> list[dict[str, Any]]:
    """Return the branch's commits as the API lists them, each created by GitHub."""
    commits = []
    for sha in git(repo, 'rev-list', '--reverse', 'main..HEAD').split():
        _, *parents = git(repo, 'rev-list', '--parents', '-n1', sha).split()
        author = git(repo, 'log', '-1', '--format=%an', sha)
        commits.append(
            {
                'sha': sha,
                'parents': [{'sha': parent} for parent in parents],
                'author': None if author == _NO_ACCOUNT else {'login': author},
                'committer': {'login': 'web-flow'},
                'commit': {
                    'verification': {
                        'verified': True,
                        'reason': 'valid',
                        'payload': (
                            f'tree {_ZERO}\n'
                            f'author {author} <{author}@example.invalid> 0 +0000\n'
                            'committer GitHub <noreply@github.com> 0 +0000\n\nbuild: x'
                        ),
                    }
                },
            }
        )
    return commits


@dataclass
class _Answers:
    """What the API says where a test needs it to differ from the branch."""

    commits: list[dict[str, Any]] | None = None
    total: object = None
    head: str | None = None
    event_head: str | None = None
    pushes: list[dict[str, Any]] = field(default_factory=list)
    # What the push history says first, one read each, before it says `pushes`.
    early_pushes: list[object] = field(default_factory=list)


def _verify(tmp_path: Path, repo: Path, answers: _Answers | None = None) -> Run:
    """Run the step on `repo`'s branch, with Dependabot having pushed it by default."""
    answers = answers or _Answers()
    commits = _listed(repo) if answers.commits is None else answers.commits
    head = answers.head or tip(repo)
    api: dict[str, object] = {
        f'repos/{REPO}/pulls/{PR}': {
            'head': {'sha': head},
            'commits': len(commits) if answers.total is None else answers.total,
        },
        f'repos/{REPO}/pulls/{PR}/commits': commits,
        f'repos/{REPO}/activity': answers.pushes or [_created(head)],
    }
    for login, permission in {_ADMIN: 'admin', _FLAKY: 'admin'}.items():
        api[_permission(login)] = {'permission': permission}
    for login in (_NON_ADMIN, _APP):
        api[_permission(login)] = {'permission': 'write'}
    return run_step(
        _STEP,
        tmp_path,
        State(
            api=api,
            api_first={f'repos/{REPO}/activity': answers.early_pushes},
            fail={_permission(_FLAKY): 1},
        ),
        env={
            'AUTHOR': DEPENDABOT,
            'EVENT_HEAD': answers.event_head or head,
            'HEAD_REF': 'bump',
        },
        cwd=runner_clone(tmp_path, repo),
    )


def _permission(login: str) -> str:
    """Return the API path of a login's permission on the repository."""
    return f'repos/{REPO}/collaborators/{login}/permission'


def _lookups(run: Run) -> list[str]:
    """Return the logins whose permission the step asked for, in order."""
    return [name.split('/')[4] for name in run.names if name.endswith('/permission')]


def _assert_held(run: Run, reason: str) -> None:
    """Assert that the step finished, trusted nothing, and said why."""
    assert run.returncode == 0, run.stderr
    assert run.outputs == {'trusted': 'false'}
    assert reason in run.log


def _assert_trusted(run: Run) -> None:
    """Assert that the step trusted the head."""
    assert run.returncode == 0, run.stderr
    assert run.outputs.get('trusted') == 'true', run.log


def _edited_merge(repo: Path, author: str) -> None:
    """Merge main cleanly as `author`, then amend an extra edit into the merge."""
    git(repo, 'merge', '-q', '--no-ff', '--no-edit', 'main', author=author)
    (repo / 'c.txt').write_text(f'c, edited in the merge by {author}\n', 'utf-8')
    git(repo, 'commit', '-q', '--amend', '--no-edit', '--all', author=author)


def _resolved_merge(repo: Path, author: str) -> None:
    """Merge a conflicting main as `author`, resolved by hand with an extra edit."""
    git(repo, 'switch', '-q', 'main')
    commit(repo, 'a.txt', 'a, changed on main', author=_ADMIN)
    git(repo, 'switch', '-q', 'bump')
    with pytest.raises(subprocess.CalledProcessError):
        git(repo, 'merge', '-q', '--no-edit', 'main', author=author)
    (repo / 'a.txt').write_text('whatever the resolver typed\n', 'utf-8')
    (repo / 'c.txt').write_text('and an edit elsewhere\n', 'utf-8')
    git(repo, 'add', 'a.txt', 'c.txt')
    git(repo, 'commit', '-q', '--no-edit', author=author)


def _catch_up(repo: Path, author: str = _APP) -> None:
    """Merge main cleanly as `author`."""
    git(repo, 'merge', '-q', '--no-ff', '--no-edit', 'main', author=author)


def test_a_trusted_verdict_names_the_head_it_inspected(tmp_path: Path) -> None:
    """A trusted run outputs its head commit, which approving and merging then name."""
    repo = dependabot_branch(tmp_path)

    run = _verify(tmp_path, repo)

    _assert_trusted(run)
    assert run.outputs == {'trusted': 'true', 'head': tip(repo)}


@pytest.mark.parametrize(
    'change',
    (
        {'verified': False, 'reason': 'unsigned', 'payload': None},
        {'reason': 'unverified_email'},
        {'payload': f'tree {_ZERO}\ncommitter someone <someone@example.invalid> 0'},
    ),
    ids=['unsigned', 'invalid-signature', 'other-committer-in-the-payload'],
)
def test_a_commit_whose_signature_is_not_githubs_holds(
    tmp_path: Path, change: Mapping[str, Any]
) -> None:
    """Only a commit GitHub signed as its own committer counts as created by GitHub."""
    repo = dependabot_branch(tmp_path)
    commits = _listed(repo)
    commits[0]['commit']['verification'] |= change

    run = _verify(tmp_path, repo, _Answers(commits=commits))

    _assert_held(run, 'a commit was not created by GitHub; holding.')


@pytest.mark.parametrize('committer', ({'login': 'contributor'}, None))
def test_a_commit_someone_else_committed_holds(
    tmp_path: Path, committer: dict[str, str] | None
) -> None:
    """A valid signature by anyone but GitHub is a push from outside, not the bot's."""
    repo = dependabot_branch(tmp_path)
    commits = _listed(repo)
    commits[0]['committer'] = committer

    run = _verify(tmp_path, repo, _Answers(commits=commits))

    _assert_held(run, 'a commit was not created by GitHub; holding.')


def test_a_plain_commit_by_another_author_holds(tmp_path: Path) -> None:
    """A commit made in GitHub's editor is GitHub's, but not the bot's."""
    repo = dependabot_branch(tmp_path)
    commit(repo, 'c.txt', 'c, edited on github.com', author=_ADMIN)

    run = _verify(tmp_path, repo)

    _assert_held(run, f'non-merge commit authored by {_ADMIN}; holding.')


@pytest.mark.parametrize('merger', ('github-actions[bot]', _NON_ADMIN, _ADMIN))
def test_a_clean_merge_keeps_the_pull_request_trusted(
    tmp_path: Path, merger: str
) -> None:
    """A clean merge of two branches passes, whoever authored it, with no lookup."""
    repo = dependabot_branch(tmp_path)
    _catch_up(repo, merger)

    run = _verify(tmp_path, repo)

    _assert_trusted(run)
    assert _lookups(run) == []


def test_an_admins_resolved_merge_with_extra_edits_keeps_it_trusted(
    tmp_path: Path,
) -> None:
    """An admin's merge passes even when it resolves a conflict and edits more."""
    repo = dependabot_branch(tmp_path)
    _resolved_merge(repo, _ADMIN)

    run = _verify(tmp_path, repo)

    _assert_trusted(run)
    assert _lookups(run) == [_ADMIN]


def test_an_admin_is_looked_up_once_for_several_merges(tmp_path: Path) -> None:
    """Two edited merges by one admin both pass on a single permission lookup."""
    repo = dependabot_branch(tmp_path)
    _edited_merge(repo, _ADMIN)
    git(repo, 'switch', '-q', 'main')
    commit(repo, 'b.txt', 'b, changed on main again', author=_ADMIN)
    git(repo, 'switch', '-q', 'bump')
    _edited_merge(repo, _ADMIN)

    run = _verify(tmp_path, repo)

    _assert_trusted(run)
    assert _lookups(run) == [_ADMIN]


@pytest.mark.parametrize(
    ('merger', 'lookups'),
    ((_NON_ADMIN, [_NON_ADMIN]), (_FLAKY, [_FLAKY]), (_NO_ACCOUNT, [])),
    ids=['non-admin', 'failed-lookup', 'no-account'],
)
def test_an_edited_merge_by_anyone_but_an_admin_holds(
    tmp_path: Path, merger: str, lookups: list[str]
) -> None:
    """An extra edit in a merge holds it unless an admin made it."""
    repo = dependabot_branch(tmp_path)
    _edited_merge(repo, merger)

    run = _verify(tmp_path, repo)

    _assert_held(run, _HELD_MERGE)
    assert _lookups(run) == lookups


def test_a_conflict_a_non_admin_resolved_by_hand_holds(tmp_path: Path) -> None:
    """A merge resolved by hand holds the pull request, though GitHub signs it."""
    repo = dependabot_branch(tmp_path)
    _resolved_merge(repo, _NON_ADMIN)

    _assert_held(_verify(tmp_path, repo), _HELD_MERGE)


def test_an_octopus_merge_by_a_non_admin_holds(tmp_path: Path) -> None:
    """A clean merge of three branches has three parents, so it is not mechanical."""
    repo = dependabot_branch(tmp_path)
    git(repo, 'switch', '-qc', 'side', 'main~1')
    commit(repo, 'c.txt', 'c, changed on side')
    git(repo, 'switch', '-q', 'bump')
    git(repo, 'merge', '-q', '--no-ff', '--no-edit', 'main', 'side', author=_NON_ADMIN)

    _assert_held(_verify(tmp_path, repo), _HELD_MERGE)


@pytest.mark.parametrize('total', ('null', '3abc', ''))
def test_a_commit_count_that_is_not_an_integer_fails(
    tmp_path: Path, total: str
) -> None:
    """A count that is not an integer fails the step, leaving `trusted` unset."""
    run = _verify(tmp_path, dependabot_branch(tmp_path), _Answers(total=total))

    assert run.returncode != 0
    assert run.outputs == {}
    assert "could not read the PR's commit count; holding." in run.log


@pytest.mark.parametrize(
    ('total', 'reason'),
    ((251, '251 commits exceeds the 250'), (2, 'inspected 1 of 2 commits')),
)
def test_a_listing_that_can_be_partial_holds(
    tmp_path: Path, total: int, reason: str
) -> None:
    """The commits endpoint stops at 250 without an error, so the counts must agree."""
    run = _verify(tmp_path, dependabot_branch(tmp_path), _Answers(total=total))

    _assert_held(run, reason)


def test_a_head_that_moved_during_the_check_holds(tmp_path: Path) -> None:
    """A head the API reports that is not the commit inspected holds, naming no head."""
    repo = dependabot_branch(tmp_path)

    run = _verify(tmp_path, repo, _Answers(head=git(repo, 'rev-parse', 'main')))

    _assert_held(run, 'the head moved while it was being inspected; holding.')


def test_a_head_this_event_did_not_bring_holds(tmp_path: Path) -> None:
    """A run vouches only for its own event's head, never for a later push's."""
    repo = dependabot_branch(tmp_path)

    run = _verify(tmp_path, repo, _Answers(event_head=git(repo, 'rev-parse', 'main')))

    _assert_held(run, 'the head is no longer the one this event brought; holding.')


@pytest.mark.parametrize('pusher', (_NON_ADMIN, _APP))
def test_a_plain_commit_pushed_by_anyone_but_the_bot_or_an_admin_holds(
    tmp_path: Path, pusher: str
) -> None:
    """A commit authored as the bot passes the per-commit rules; its pusher does not.

    GitHub signs a commit an App or a token creates through its API, with any author, so
    only the push, which GitHub attributes itself, shows who added it.
    """
    repo = dependabot_branch(tmp_path)
    created = tip(repo)
    commit(repo, 'c.txt', 'c, changed by someone posing as the bot')
    pushes = [_pushed(pusher, created, tip(repo)), _created(created)]

    _assert_held(_verify(tmp_path, repo, _Answers(pushes=pushes)), _NOT_CLEAN)


def test_a_clean_merge_pushed_by_an_app_keeps_it_trusted(tmp_path: Path) -> None:
    """A catch-up push is a clean merge of main, so an App pushing one passes.

    Main's own commits come in with the merge; they are not the pusher's, so only the
    merge is held to the rule.
    """
    repo = dependabot_branch(tmp_path)
    created = tip(repo)
    _catch_up(repo)
    pushes = [_pushed(_APP, created, tip(repo)), _created(created)]

    run = _verify(tmp_path, repo, _Answers(pushes=pushes))

    _assert_trusted(run)
    assert _lookups(run) == [_APP]


def test_a_plain_commit_hidden_behind_a_clean_merge_holds(tmp_path: Path) -> None:
    """A plain commit brought in through a merge's second parent is still checked."""
    repo = dependabot_branch(tmp_path)
    created = tip(repo)
    git(repo, 'switch', '-qc', 'smuggled', 'main')
    commit(repo, 'c.txt', 'c, smuggled in')
    git(repo, 'switch', '-q', 'bump')
    git(repo, 'merge', '-q', '--no-ff', '--no-edit', 'smuggled', author=_APP)
    pushes = [_pushed(_APP, created, tip(repo)), _created(created)]

    _assert_held(_verify(tmp_path, repo, _Answers(pushes=pushes)), _NOT_CLEAN)


def test_a_held_push_stays_held_after_a_clean_push(tmp_path: Path) -> None:
    """A clean catch-up push does not vouch for a plain commit an earlier push added."""
    repo = dependabot_branch(tmp_path)
    created = tip(repo)
    smuggled = commit(repo, 'c.txt', 'c, changed by someone posing as the bot')
    _catch_up(repo)
    pushes = [
        _pushed(_APP, smuggled, tip(repo)),
        _pushed(_APP, created, smuggled),
        _created(created),
    ]

    run = _verify(tmp_path, repo, _Answers(pushes=pushes))

    _assert_held(run, f'{_APP} pushed {smuggled}, which is not a clean merge')


@pytest.mark.parametrize(('pusher', 'trusted'), ((_NON_ADMIN, False), (_ADMIN, True)))
def test_a_merge_authored_as_an_admin_passes_only_when_an_admin_pushed_it(
    tmp_path: Path, pusher: str, *, trusted: bool
) -> None:
    """An author login comes from an email, so the pusher decides a resolved merge."""
    repo = dependabot_branch(tmp_path)
    created = tip(repo)
    _resolved_merge(repo, _ADMIN)
    pushes = [_pushed(pusher, created, tip(repo)), _created(created)]

    run = _verify(tmp_path, repo, _Answers(pushes=pushes))

    assert run.returncode == 0, run.stderr
    assert run.outputs['trusted'] == str(trusted).lower(), run.log


def test_a_change_other_than_a_push_holds(tmp_path: Path) -> None:
    """Only a push or a branch creation can be checked commit by commit."""
    repo = dependabot_branch(tmp_path)
    created = tip(repo)
    _catch_up(repo)
    pushes = [_pushed(_APP, created, tip(repo), change='pr_merge'), _created(created)]

    run = _verify(tmp_path, repo, _Answers(pushes=pushes))

    _assert_held(run, f'{_APP} changed the branch by pr_merge; holding.')


def test_only_pushes_since_the_branch_was_last_created_count(tmp_path: Path) -> None:
    """Pushes to an earlier branch of the same name are never read.

    Their commits are made up here, so reading them would fail the step.
    """
    repo = dependabot_branch(tmp_path)
    pushes = [
        _created(tip(repo)),
        _pushed(_NON_ADMIN, 'e' * 40, 'f' * 40),
        _created('e' * 40),
    ]

    run = _verify(tmp_path, repo, _Answers(pushes=pushes))

    _assert_trusted(run)
    assert _lookups(run) == []


def test_a_push_history_that_does_not_reach_the_head_holds(tmp_path: Path) -> None:
    """A history whose newest push is not the head is read again, then holds."""
    repo = dependabot_branch(tmp_path)
    pushes = [_created(git(repo, 'rev-parse', 'main'))]

    run = _verify(tmp_path, repo, _Answers(pushes=pushes))

    _assert_held(run, "the branch's push history does not reach its head; holding.")
    assert run.sleeps == ['15'] * 7


def test_a_push_that_github_lists_late_is_trusted(tmp_path: Path) -> None:
    """A new branch has no history at first, so an empty one is read again."""
    repo = dependabot_branch(tmp_path)

    run = _verify(tmp_path, repo, _Answers(early_pushes=[[]] * 7))

    _assert_trusted(run)
    assert run.sleeps == ['15'] * 7


def test_a_push_history_with_a_gap_holds(tmp_path: Path) -> None:
    """A missing push leaves its commits unread, so a break in the chain holds."""
    repo = dependabot_branch(tmp_path)
    created = tip(repo)
    smuggled = commit(repo, 'c.txt', 'c, changed by someone posing as the bot')
    _catch_up(repo)
    pushes = [_pushed(_APP, smuggled, tip(repo)), _created(created)]

    run = _verify(tmp_path, repo, _Answers(pushes=pushes))

    _assert_held(run, "the branch's push history skips a change; holding.")


def test_a_push_history_that_does_not_reach_the_creation_holds(tmp_path: Path) -> None:
    """A history with no branch creation may be missing the pushes that matter."""
    repo = dependabot_branch(tmp_path)
    pushes = [_pushed(DEPENDABOT, 'e' * 40, tip(repo))]

    run = _verify(tmp_path, repo, _Answers(pushes=pushes))

    _assert_held(run, "the branch's push history does not reach its creation;")


@pytest.mark.parametrize(
    ('pusher', 'trusted'), ((_NON_ADMIN, False), (DEPENDABOT, True), (_ADMIN, True))
)
def test_a_rewrite_passes_only_from_the_bot_or_an_admin(
    tmp_path: Path, pusher: str, *, trusted: bool
) -> None:
    """Dependabot rebases its own branches, so its force pushes pass, as admins' do."""
    repo = dependabot_branch(tmp_path)
    created = tip(repo)
    replaced = commit(repo, 'c.txt', 'c, before the rewrite')
    # Kept by a ref, as GitHub keeps a commit a force push replaced.
    git(repo, 'update-ref', 'refs/keep/replaced', replaced)
    git(repo, 'reset', '-q', '--hard', 'HEAD~1')
    commit(repo, 'c.txt', 'c, after the rewrite')
    pushes = [
        _pushed(pusher, replaced, tip(repo), change='force_push'),
        _pushed(DEPENDABOT, created, replaced),
        _created(created),
    ]

    run = _verify(tmp_path, repo, _Answers(pushes=pushes))

    assert run.returncode == 0, run.stderr
    assert run.outputs['trusted'] == str(trusted).lower(), run.log
