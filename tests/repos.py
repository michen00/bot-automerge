"""Throwaway git repositories that stand for a pull request's branch and its origin."""

import subprocess
from pathlib import Path

from tests.harness import PR, git_env

DEPENDABOT = 'dependabot[bot]'
# The fixtures' own caller of the workflow, as the default branch holds it.
CALLER = '.github/workflows/auto.yml'
CALLER_TEXT = (
    'jobs:\n'
    '  bot-automerge:\n'
    '    uses: someone/bot-automerge/.github/workflows/bot-automerge.yml@{pin}'
)


def git(repo: Path, *args: str, author: str = DEPENDABOT) -> str:
    """Run git in `repo` as `author`, committed by GitHub, and return its output."""
    done = subprocess.run(
        ['git', *args],
        cwd=repo,
        env=git_env(
            GIT_AUTHOR_NAME=author,
            GIT_AUTHOR_EMAIL=f'{author}@example.invalid',
            GIT_COMMITTER_NAME='GitHub',
            GIT_COMMITTER_EMAIL='noreply@github.com',
        ),
        capture_output=True,
        text=True,
        check=True,
    )
    return done.stdout.strip()


def write(repo: Path, name: str, text: str) -> None:
    """Write one line, or a few, to a file in `repo`."""
    path = repo / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(f'{text}\n', encoding='utf-8')


def commit(repo: Path, name: str, text: str, *, author: str = DEPENDABOT) -> str:
    """Commit a change to one file and return the commit."""
    write(repo, name, text)
    git(repo, 'add', name)
    git(repo, 'commit', '-qm', f'build: change {name}', author=author)
    return tip(repo)


def tip(repo: Path) -> str:
    """Return the checked-out branch's newest commit."""
    return git(repo, 'rev-parse', 'HEAD')


def dependabot_branch(tmp_path: Path) -> Path:
    """Build a repository on a Dependabot-style branch that main has moved on from.

    The branch changes a.txt and main changes b.txt, so merging main is clean.

    Returns:
        The repository, with the branch `bump` checked out.
    """
    repo = tmp_path / 'dev'
    repo.mkdir()
    git(repo, 'init', '-q', '-b', 'main')
    for name in ('a', 'b', 'c'):
        write(repo, f'{name}.txt', name)
    write(repo, CALLER, CALLER_TEXT.format(pin='1' * 40))
    git(repo, 'add', '.')
    git(repo, 'commit', '-qm', 'chore: start', author='michen00')
    git(repo, 'switch', '-qc', 'bump')
    commit(repo, 'a.txt', 'a, bumped')
    git(repo, 'switch', '-q', 'main')
    commit(repo, 'b.txt', 'b, changed on main', author='michen00')
    git(repo, 'switch', '-q', 'bump')
    return repo


def runner_clone(tmp_path: Path, repo: Path) -> Path:
    """Clone `repo`'s main as the checkout step does, from an origin like GitHub's.

    The origin serves the checked-out branch as the pull request's head.

    Returns:
        The clone.
    """
    origin = tmp_path / 'origin.git'
    git(tmp_path, 'clone', '-q', '--mirror', str(repo), str(origin))
    git(origin, 'update-ref', f'refs/pull/{PR}/head', tip(repo))
    # GitHub serves a commit by its SHA after a force push has left it unreachable.
    git(origin, 'config', 'uploadpack.allowAnySHA1InWant', 'true')
    clone = tmp_path / 'runner'
    git(tmp_path, 'clone', '-q', '--branch', 'main', str(origin), str(clone))
    return clone
