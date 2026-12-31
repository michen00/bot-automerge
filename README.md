# Bot auto-merge

[![Build Status](https://img.shields.io/github/actions/workflow/status/michen00/bot-automerge/ci.yml?branch=main&style=plastic)](https://github.com/michen00/bot-automerge/actions/workflows/ci.yml)
[![Release](https://img.shields.io/github/v/release/michen00/bot-automerge?style=plastic)](https://github.com/michen00/bot-automerge/releases)
[![PRs Welcome](https://img.shields.io/badge/PRs-welcome-brightgreen?style=plastic)](CONTRIBUTING.md)
[![License](https://img.shields.io/github/license/michen00/bot-automerge?style=plastic)](LICENSE)

`michen00/bot-automerge` is a reusable GitHub Actions workflow that approves pull requests from Dependabot, and from other bots you name, and squash-merges them once CI passes. Before it approves anything, it checks that GitHub created every commit, and that every push by someone other than the bot or an admin added only clean merges. It approves and merges only the commit it checked.

## Contents

- [Usage](#usage)
- [Inputs and secrets](#inputs-and-secrets)
- [What merges and what waits](#what-merges-and-what-waits)
- [The kill switch](#the-kill-switch)
- [Updating this workflow](#updating-this-workflow)
- [Security](#security)
- [Limitations](#limitations)
- [Alternatives](#alternatives)
- [Documentation](#documentation-)

## Usage

Set up the repository first:

1. In Settings, General, turn on **Allow squash merging** and, unless you use [`wait-for-checks`](#inputs-and-secrets), **Allow auto-merge**.
2. In Settings, Actions, General, turn on **Allow GitHub Actions to create and approve pull requests**.
3. Add a ruleset for the default branch that requires at least one CI check and one approval, with **Dismiss stale pull request approvals when new commits are pushed** turned on. The workflow gives that approval, as `github-actions[bot]`. If the ruleset also requires a second approval or a code owner's, someone else must give it. Without the dismissal, a commit pushed after auto-merge is on could merge before the workflow checks it, so the workflow holds every pull request. If you cannot require a check, see [`wait-for-checks`](#inputs-and-secrets).
4. Create a label named `do not auto-merge`.
5. In a public repository, allow the `pull_request_target` event, which [GitHub blocks there by default](https://docs.github.com/en/actions/reference/security/securely-using-pull_request_target#default-policy-for-pull_request_target). In Settings, Actions, Policies, create an active policy that targets only `.github/workflows/bot-automerge.yml` and whose event rule allows only `pull_request_target`. Without it, every run ends in a startup failure and nothing merges.

Then save one of these as `.github/workflows/bot-automerge.yml`. Pin the full commit SHA of a [release](https://github.com/michen00/bot-automerge/releases), with its version in a comment.

A merge made with `GITHUB_TOKEN` starts no other workflow, so CI and deployments that run on a push to the default branch do not run. A merge made as a GitHub App starts them.

### With a GitHub App

Install the App on the repository, with read and write access to Contents and Pull requests. Store its client ID as the Actions variable `APP_CLIENT_ID` and its private key as the Actions secret `APP_PRIVATE_KEY`. If either is missing, or GitHub refuses the App a token, the workflow merges with `GITHUB_TOKEN` instead and says so in the run's log.

```yaml
name: Bot auto-merge

on:
  pull_request_target:
    types: [opened, synchronize, reopened, labeled, unlabeled]

permissions: {}

jobs:
  bot-automerge:
    permissions:
      actions: read
      checks: read
      contents: write
      pull-requests: write
      statuses: read
    uses: michen00/bot-automerge/.github/workflows/bot-automerge.yml@<full-commit-sha> # vX.Y.Z
    with:
      app-client-id: ${{ vars.APP_CLIENT_ID }}
    secrets:
      app-private-key: ${{ secrets.APP_PRIVATE_KEY }}
```

### Without an App

```yaml
name: Bot auto-merge

on:
  pull_request_target:
    types: [opened, synchronize, reopened, labeled, unlabeled]

permissions: {}

jobs:
  bot-automerge:
    permissions:
      actions: read
      checks: read
      contents: write
      pull-requests: write
      statuses: read
    uses: michen00/bot-automerge/.github/workflows/bot-automerge.yml@<full-commit-sha> # vX.Y.Z
```

Keep three things as they are:

- **The trigger.** `pull_request_target` runs the default branch's copy of your workflow and gives it the Actions secrets. On `pull_request`, a run that Dependabot starts gets only Dependabot secrets, and it runs the pull request's own copy. The workflow refuses to run on `pull_request`.
- **The permissions.** GitHub does not start a called workflow that asks for more than its caller grants.
- **No `concurrency` key.** The workflow sets its own. A group on the caller could cancel the job that turns auto-merge off.

## Inputs and secrets

| Input | Default | Meaning |
| --- | --- | --- |
| `trusted-bots` | `'["dependabot[bot]"]'` | JSON array of the bot logins whose pull requests may merge. Each must end in `[bot]`, and must create its commits through GitHub's API, because the workflow holds a commit pushed with `git`. Every listed bot except Dependabot can merge any change that passes CI. |
| `required-checks` | empty | Checks the base branch must require before the workflow turns auto-merge on, one per line. Empty means at least one check of any name. |
| `wait-for-checks` | `false` | Wait for every other check on the head commit, up to 25 minutes, and then merge directly. Use it only when the base branch cannot require a check. It cannot be combined with `required-checks`. If the branch requires approvals, have it dismiss old ones, because the workflow does not check that here. |
| `kill-switch-label` | `do not auto-merge` | The label that keeps a pull request from being merged automatically. |
| `app-client-id` | empty | Client ID of the GitHub App to merge as. |

| Secret | Meaning |
| --- | --- |
| `app-private-key` | Private key of the App that `app-client-id` names. Optional. |

## What merges and what waits

A pull request merges without a person only when all of these hold:

- A bot in `trusted-bots` opened it, from a branch in the same repository.
- It does not have the kill-switch label.
- GitHub created and signed every commit, and each one is either the bot's own or a merge. A merge must be a clean merge of two parents, as **Update branch** makes, or an admin's.
- Everything anyone else pushed to the branch is a clean merge, unless an admin pushed it.
- It does not change the workflow file that calls this one.
- For Dependabot, the update type is known. Patch, minor, and major updates all qualify. Another bot's pull request needs no update type.
- CI covers it: the base branch requires a check, or `wait-for-checks` is on and the checks passed.
- A ruleset on the base branch requires an approval and dismisses it when a commit is pushed, or `wait-for-checks` is on. Branch protection does not count, because the workflow's token cannot read its review settings.

Anything else waits for a person. If either of the first two conditions fails, GitHub skips the Auto-merge job, so there is no log. Otherwise, the run's log says why.

If a commit or a push fails its check, a new commit arrives during the run, the pull request has more than 250 commits, or the run itself fails, the run turns off auto-merge that is already on, whoever turned it on. If the run holds the pull request for any other reason, it turns auto-merge off only if an app turned it on, so you can still turn it on yourself.

To have the workflow check a held pull request again, or check one that was opened before you added the workflow, add or remove any label other than the kill switch.

## The kill switch

Add the `do not auto-merge` label to stop a pull request from merging automatically. On any pull request, the label also turns off auto-merge that is already on, whoever turned it on. Remove the label to let the workflow try again.

The label does not withdraw an approval that the workflow already gave, and it does not turn off auto-merge that someone turns on after the label is added.

## Updating this workflow

Dependabot's `github-actions` updates include the pinned SHA and its version comment. The workflow never merges that pull request itself, because the old version would be approving its own replacement. Review and merge it by hand.

If you group those updates in `.github/dependabot.yml`, leave this one out of the group. Otherwise the whole group waits for you:

```yaml
groups:
  actions:
    patterns: ['*']
    exclude-patterns: ['michen00/bot-automerge*']
```

## Security

- **No pull request code runs.** The workflow checks out only the default branch. It fetches the pull request's commits as Git objects, to compare them, and never checks them out.
- **The App key goes to one place.** Your caller passes it as a named secret, and the workflow passes it only to `actions/create-github-app-token`, which asks for a token limited to Contents and Pull requests. Keep the key in the Actions secret store, not the Dependabot one.
- **Pin a commit SHA.** The workflow runs with a write token and your App key. A tag can be moved, and a commit SHA cannot. See [SECURITY.md](SECURITY.md).

## Limitations

- It squash-merges. There is no input for another merge method.
- Call it directly from the workflow that has the trigger. Behind another reusable workflow, it could not see a change to its own pin, so it refuses to merge.
- Pull requests with more than 250 commits wait for a person, because GitHub's API lists no more than that.
- Green CI says nothing about code that a pull request does not run, such as a deployment workflow. An update to that code merges untested.

## Alternatives

Many repositories need less than this:

- [GitHub's own recipe](https://docs.github.com/en/code-security/tutorials/secure-your-dependencies/automate-dependabot-with-actions) is a short workflow that turns on auto-merge for Dependabot. It does not check who else pushed to the branch.
- [`fastify/github-action-merge-dependabot`](https://github.com/fastify/github-action-merge-dependabot) adds version limits, package exclusions, and merge windows, for Dependabot only. By default, it skips a pull request that has any commit by someone else, such as the merge that **Update branch** makes.
- [Renovate](https://docs.renovatebot.com/key-concepts/automerge/) can merge its own pull requests.

This workflow is for repositories that merge their default branch into open bot pull requests, that trust more than one bot, or that want every push checked before anything merges.

## Documentation [![Ask DeepWiki](https://deepwiki.com/badge.svg)](https://deepwiki.com/michen00/bot-automerge)

- [Releases](https://github.com/michen00/bot-automerge/releases): each version's notes
- [SECURITY.md](SECURITY.md): supported versions, reporting a vulnerability privately, and guidance for workflows that call this one
- [CONTRIBUTING.md](CONTRIBUTING.md): setup, checks, and commits and pull requests
- [RELEASING.md](RELEASING.md): choosing the version, cutting a release, and how callers pin one
- [Code of conduct](https://github.com/michen00/.github/blob/main/CODE_OF_CONDUCT.md): what everyone taking part agrees to
