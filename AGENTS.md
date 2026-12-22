# Agent guidance

This repository is one public reusable GitHub Actions workflow, `.github/workflows/bot-automerge.yml`, and the tests that pin its behavior. [CONTRIBUTING.md](CONTRIBUTING.md) has the setup, the checks to run, and the commit rules.

- **Nothing private.** Never name a private repository, an issue-tracker key, or a person other than the owner, `michen00`, in a file, commit message, or pull request. The only organizations to name are those of public projects that the workflow uses or the README compares it with.
- **No pull request code.** The workflow runs with a write token and the caller's App key, so no step may check out or run anything from the pull request.
- **Fail closed.** A read that fails ends the step or counts as "do not merge". Never add `2>/dev/null` or `|| true` to a read that a verdict depends on.
- **Only the checked commit.** The approval and the merge both name the commit that the provenance step checked. Arming binds only that moment, so never arm unless the base branch dismisses an approval on a later push.
- **Tests run the steps as written.** When one fails after a workflow change, the behavior changed. Decide whether that was intended before editing the test.
- **Comments carry one fact that prevents a regression.** History and reasoning belong in commit messages and pull requests.
- **No releases unless asked.** [RELEASING.md](RELEASING.md) covers versions and tags.
