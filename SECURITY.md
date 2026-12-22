# Security policy

## Supported versions

Only the latest release receives fixes. There is no floating major tag, so a fix reaches a repository when its pin moves to the release that carries it.

## Reporting a vulnerability

Use GitHub's private vulnerability reporting: [report a vulnerability](https://github.com/michen00/bot-automerge/security/advisories/new). Please do not open a public issue for a security report.

This is a personal project maintained on a best-effort basis. The maintainer aims to acknowledge a report within a week and ships fixes as patch releases.

## Guidance for repositories that use the workflow

The workflow runs with a token that can approve and merge pull requests, and with your App key, so treat it as part of your supply chain:

- Pin it to a full commit SHA with the version in a comment. Dependabot's `github-actions` ecosystem updates both.
- Review each update to the pin. The workflow leaves those pull requests for you.
- Store the App private key as an Actions secret, not a Dependabot secret. The key can mint a token for every repository the App is installed on.
- Give the App only Contents and Pull requests access, unless another workflow needs more.
- Add only bots you trust to `trusted-bots`. Every listed bot except Dependabot can merge any change that passes CI.

## What the workflow does not protect against

- An admin, or anyone who holds an admin's credentials. An admin's pushes and merges are trusted.
- A malicious release of a dependency. The workflow merges what the bot proposes once CI passes. A Dependabot cooldown gives others time to notice a bad release.
