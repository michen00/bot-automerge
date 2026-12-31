# Contributing

Issues and pull requests are welcome. Please follow the [code of conduct](https://github.com/michen00/.github/blob/main/CODE_OF_CONDUCT.md) in every interaction.

## Questions, bugs, and ideas

Search the [issues](https://github.com/michen00/bot-automerge/issues) first. A bug report should give the version you pin, the workflow that calls this one, the log of the step that failed with tokens redacted, what you expected, and what happened instead. Report a security problem privately, as [SECURITY.md](SECURITY.md) describes, never in an issue.

## Setup

You need [uv](https://docs.astral.sh/uv/), git, bash, and [jq](https://jqlang.org/).

```sh
git clone https://github.com/michen00/bot-automerge.git
cd bot-automerge
uv sync --locked
uv run --locked pre-commit install
```

## Checks

```sh
uv run --locked pytest -n auto
uv run --locked pre-commit run --all-files
```

CI runs both on every pull request that targets `main`.

The tests run each step's script as the workflow has it, under bash, against a stand-in for `gh` and throwaway git repositories. A change to what a step does needs the matching test change in the same pull request.

## Commits and pull requests

Commit messages follow [Conventional Commits](https://www.conventionalcommits.org/): `type(scope): subject`, with the scope optional, a lowercase subject, a first line of at most 50 characters, and body lines of at most 72. gitlint checks each message once the hooks are installed. A pull request title should follow the same rules. Two workflows check the title and description and post the findings as one comment.

`.github/workflows/sync-template.yml` lists the config files that this repository keeps identical to [michen00/template](https://github.com/michen00/template). Propose a change to one of them there.

Prose in documentation, comments, and messages uses American spelling, the serial comma, "pull request" without a hyphen even as a modifier, and absolute dates such as 2026-06-11. Workflow examples use a `<full-commit-sha>` placeholder, because Dependabot updates no Markdown file.
