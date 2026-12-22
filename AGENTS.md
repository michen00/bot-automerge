# Agent guidance

This repository is one public reusable GitHub Actions workflow, `.github/workflows/bot-automerge.yml`, and the pytest tests that pin its behavior.

## Layout

- `.github/workflows/bot-automerge.yml`: the workflow. The `automerge` job checks, approves, and merges a bot's pull request. The `disarm` job turns auto-merge off when the kill-switch label is added.
- `tests/`: the tests. `harness.py` runs a step's own `run:` body under bash, `fake_gh.py` stands in for `gh`, and `repos.py` builds throwaway git repositories. git and jq are the real ones.
- `.github/workflows/ci.yml`: pre-commit and pytest.
- `.github/workflows/pr-checks.yml`: checks each pull request's title and description with `michen00/pr-checks`. `.github/workflows/pr-checks-comment.yml` posts the findings as one comment on the pull request.
- `.github/workflows/sync-template.yml`: opens a pull request when `michen00/template` changes a config file that the two share. Change those files there, not here.

## Commands

Setup needs uv, git, bash, and jq.

```sh
uv sync --locked                             # install the locked dev dependencies
uv run --locked pre-commit install           # install the commit and commit-message hooks
uv run --locked pytest -n auto               # run the tests
uv run --locked pre-commit run --all-files   # run every hook, as CI does
```

## Hard rules

- The repository is public. Except for the public projects that it uses or compares itself with, never name an organization. Never name a private repository, an issue-tracker key, or a person other than the owner, `michen00`, in a file, commit message, or pull request.
- The workflow runs on `pull_request_target` with a write token and the caller's App key. No step may check out or run anything from the pull request. The only checkout is the default branch.
- Every guard fails closed: a read that fails ends the step or counts as "do not merge". Never add `2>/dev/null` or `|| true` to a read that a verdict depends on.
- The approval and the merge both name the commit that the provenance step checked. Arming binds only that moment, so never arm unless the base branch dismisses an approval on a later push.
- A pull request that changes the calling workflow waits for a person.
- No `${{ }}` expression in a `run:` body. Pass values through `env:`.
- Pin every third-party action to a full commit SHA with its version in a comment. Dependabot updates these and no Markdown file, so documentation examples use a `<full-commit-sha>` placeholder.
- An input, a secret, a permission, or a trigger that callers depend on is the public interface. [RELEASING.md](RELEASING.md) says which version a change to it needs.
- Do not tag or release unless asked, and never create a floating major tag.
- Prose uses American spelling, "pull request" unhyphenated even as a modifier, and the serial comma.
- A code comment carries one fact that prevents a regression. History and reasoning belong in commit messages and pull requests.

## Tests pin the workflow's behavior

The tests run the steps as written, so a change to what a step calls, outputs, or prints changes the matching test in the same commit. When a test fails after a workflow change, the behavior changed: decide whether that was intended before editing the test.

## Commits

Commit messages follow Conventional Commits, as `.gitlint` defines: a known type, an optional scope, a lowercase subject, and at most 50 characters in the subject line.
