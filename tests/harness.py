"""Shared test helpers: read the workflow, and run its real steps against a fake `gh`.

A step's `run:` body is executed as written, under bash, with the values its `env:`
would hold on a runner. `tests/fake_gh.py` answers its API calls; git and jq are the
real ones.
"""

import json
import os
import re
import shlex
import subprocess
import sys
from collections.abc import Mapping
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

import yaml

ROOT = Path(__file__).resolve().parents[1]
WORKFLOW_PATH = Path('.github/workflows/bot-automerge.yml')
REPO = 'owner/repo'
PR = '7'
KILL_SWITCH = 'do not auto-merge'
DEFAULT_TOKEN = 'default-token'  # noqa: S105 -- a stand-in
APP_TOKEN = 'app-token'  # noqa: S105 -- a stand-in
_FAKE_GH = Path(__file__).resolve().parent / 'fake_gh.py'


def load_yaml(text: str) -> dict[str, Any]:
    """Parse YAML with every scalar left a string, so `on` stays a key named `on`."""
    return yaml.load(text, Loader=yaml.BaseLoader)


WORKFLOW = load_yaml((ROOT / WORKFLOW_PATH).read_text(encoding='utf-8'))


def steps(job: str = 'automerge') -> list[dict[str, Any]]:
    """Return a job's steps."""
    return WORKFLOW['jobs'][job]['steps']


def step(name: str, job: str = 'automerge') -> dict[str, Any]:
    """Return the one step of a job with this name."""
    [found] = (candidate for candidate in steps(job) if candidate['name'] == name)
    return found


def flat(text: str) -> str:
    """Return a condition with each run of whitespace collapsed."""
    return ' '.join(text.split())


@dataclass
class State:
    """What the fake `gh` knows about the pull request, and how it misbehaves."""

    labels: list[str] = field(default_factory=list)
    armed: bool = False
    armed_by_a_person: bool = False
    state: str = 'OPEN'
    reviewDecision: str = ''  # noqa: N815 -- the field's name in `gh pr view --json`
    headRefOid: str = 'a' * 40  # noqa: N815 -- the field's name in `gh pr view --json`
    # The answer to each `gh pr checks` in turn; the last one repeats.
    checks: list[list[dict[str, str]]] = field(default_factory=lambda: [[]])
    # Response bodies by API path.
    api: dict[str, object] = field(default_factory=dict)
    # Bodies that an API path returns first, one call each, before the one in `api`.
    api_first: dict[str, list[object]] = field(default_factory=dict)
    # Labels that appear as auto-merge is armed, as one applied during the run does.
    labels_after_arming: list[str] = field(default_factory=list)
    # How many calls of each name fail first.
    fail: dict[str, int] = field(default_factory=dict)


@dataclass
class Run:
    """A finished step."""

    returncode: int
    log: str
    stderr: str
    outputs: dict[str, str]
    calls: list[dict[str, Any]]
    sleeps: list[str]
    state: dict[str, Any]

    @property
    def names(self) -> list[str]:
        """The names of the calls made, in order."""
        return [call['name'] for call in self.calls]

    def call(self, name: str) -> dict[str, Any]:
        """Return the one call of this name."""
        [found] = (call for call in self.calls if call['name'] == name)
        return found


def git_env(**overrides: str) -> dict[str, str]:
    """Return this environment for git, with no global or system configuration."""
    # GIT_* variables a hook runner sets would point git at this repository instead.
    env = {
        name: value for name, value in os.environ.items() if not name.startswith('GIT_')
    }
    return {
        **env,
        'GIT_CONFIG_GLOBAL': os.devnull,
        'GIT_CONFIG_NOSYSTEM': '1',
        **overrides,
    }


def _stubs(tmp_path: Path) -> Path:
    """Write `gh` and `sleep` stand-ins and return their directory."""
    bin_dir = tmp_path / 'bin'
    bin_dir.mkdir()
    command = f'{shlex.quote(sys.executable)} {shlex.quote(str(_FAKE_GH))}'
    scripts = {
        'gh': f'exec {command} "$@"',
        'sleep': 'echo "$1" >>"$FAKE_STATE/sleeps"',
    }
    for name, body in scripts.items():
        path = bin_dir / name
        path.write_text(f'#!/bin/sh\n{body}\n', encoding='utf-8')
        path.chmod(0o755)
    return bin_dir


def _lines(path: Path) -> list[str]:
    """Return a file's lines, or none when it was never written."""
    return path.read_text(encoding='utf-8').splitlines() if path.exists() else []


def run_step(
    target: Mapping[str, Any],
    tmp_path: Path,
    state: State | None = None,
    *,
    env: dict[str, str] | None = None,
    cwd: Path | None = None,
) -> Run:
    """Run a step's own script, with `env` standing for its `env:` block.

    Returns:
        The finished step.

    Raises:
        ValueError: `env` leaves out a variable the step sets, or adds one it does not.
    """
    given = {'GH_TOKEN': DEFAULT_TOKEN} | (env or {})
    declared = target.get('env', {})
    if set(declared) - {'GH_TOKEN'} != set(given) - {'GH_TOKEN'}:
        msg = f'the step sets {sorted(declared)}, not {sorted(given)}'
        raise ValueError(msg)
    fake = tmp_path / 'fake'
    fake.mkdir()
    (fake / 'state.json').write_text(json.dumps(asdict(state or State())), 'utf-8')
    output = tmp_path / 'github-output'
    output.touch()
    done = subprocess.run(
        # Actions runs a step that names no `shell:` as `bash -e {0}`.
        ['bash', '-e', '-c', target['run']],
        cwd=cwd or tmp_path,
        env=git_env(
            PATH=f'{_stubs(tmp_path)}{os.pathsep}{os.environ["PATH"]}',
            FAKE_STATE=str(fake),
            GITHUB_OUTPUT=str(output),
            GH_REPO=REPO,
            PR_NUMBER=PR,
            KILL_SWITCH=given.pop('KILL_SWITCH', KILL_SWITCH),
            **given,
        ),
        capture_output=True,
        text=True,
        check=False,
    )
    return Run(
        returncode=done.returncode,
        log=done.stdout,
        stderr=done.stderr,
        outputs=dict(line.split('=', 1) for line in _lines(output)),
        calls=[json.loads(line) for line in _lines(fake / 'calls.jsonl')],
        sleeps=_lines(fake / 'sleeps'),
        state=json.loads((fake / 'state.json').read_text(encoding='utf-8')),
    )


def readme_callers() -> list[dict[str, Any]]:
    """Return the caller workflows README.md shows."""
    readme = (ROOT / 'README.md').read_text(encoding='utf-8')
    blocks = re.findall(r'^```yaml\n(.*?)^```$', readme, re.MULTILINE | re.DOTALL)
    return [load_yaml(block) for block in blocks if '\njobs:\n' in block]
