"""Stand in for `gh`: answer the workflow's calls from a state file, through real jq.

The state is JSON at `$FAKE_STATE/state.json`; `tests.harness.State` documents its
fields. Every call is logged to `calls.jsonl` with the token it was made with. A call
the workflow is not known to make is an error, so a changed call fails its test.
"""

import json
import os
import subprocess
import sys
from collections.abc import Collection, Mapping, Sequence
from pathlib import Path
from typing import Any

STATE_DIR = Path(os.environ['FAKE_STATE'])
STATE_FILE = STATE_DIR / 'state.json'


def _view(state: Mapping[str, Any], field: str) -> object:
    """Return what `gh pr view --json` holds for one field."""
    match field:
        case 'labels':
            return [{'name': name} for name in state['labels']]
        case 'autoMergeRequest':
            if not state['armed']:
                return None
            by = {'is_bot': not state['armed_by_a_person'], 'login': 'someone'}
            return {'mergeMethod': 'SQUASH', 'enabledBy': by}
        case 'state' | 'reviewDecision' | 'headRefOid':
            return state[field]
    sys.exit(f'fake gh: unexpected field: {field}')


def _merge(flags: Collection[str]) -> str:
    """Return the name of a `gh pr merge` call."""
    if '--disable-auto' in flags:
        return 'disable'
    return 'arm' if '--auto' in flags else 'merge'


def _answer(state: dict[str, Any], args: Sequence[str]) -> tuple[str, object, str]:
    """Return a call's name, its payload, and the jq program to print it with."""
    number = os.environ['PR_NUMBER']
    match args:
        case ['pr', 'view', pr, '--json', field, '--jq', program] if pr == number:
            return f'view {field}', {field: _view(state, field)}, program
        case ['pr', 'checks', pr, '--json', 'name,bucket,workflow'] if pr == number:
            polls = state['checks']
            return 'checks', polls.pop(0) if len(polls) > 1 else polls[0], '.'
        case ['pr', 'merge', *flags] if flags[-1] == number:
            return _merge(flags), None, 'empty'
        case ['api', '-X', 'POST', path, *_] if path.endswith(f'/{number}/reviews'):
            return 'approve', None, 'empty'
        case ['api', *rest] if '--jq' in rest:
            [path] = (arg for arg in rest if arg.startswith('repos/'))
            program = rest[rest.index('--jq') + 1]
            if state['api_first'].get(path):
                return path, state['api_first'][path].pop(0), program
            if path in state['api']:
                return path, state['api'][path], program
    sys.exit(f'fake gh: unexpected call: {args}')


def main() -> None:
    """Answer one call."""
    args = sys.argv[1:]
    state = json.loads(STATE_FILE.read_text(encoding='utf-8'))
    name, payload, program = _answer(state, args)
    record = {'name': name, 'args': args, 'token': os.environ.get('GH_TOKEN', '')}
    with (STATE_DIR / 'calls.jsonl').open('a', encoding='utf-8') as log:
        log.write(f'{json.dumps(record)}\n')
    failures = state['fail'].get(name, 0)
    if failures:
        state['fail'][name] = failures - 1
    elif name == 'disable':
        state['armed'] = False
    elif name == 'arm':
        state['armed'] = True
        state['labels'] += state['labels_after_arming']
    elif name == 'merge':
        state['state'] = 'MERGED'
    STATE_FILE.write_text(json.dumps(state), encoding='utf-8')
    if failures:
        sys.exit('HTTP 502')
    subprocess.run(
        ['jq', '-r', program], input=json.dumps(payload), text=True, check=True
    )


if __name__ == '__main__':
    main()
