# Releasing

A release is a `vX.Y.Z` tag and a GitHub release for it, both made by hand. Callers pin the release's commit SHA, and Dependabot offers them the next release by its tag.

## Choose the version

Read the commits since the last release from a caller's side, following [Semantic Versioning](https://semver.org/):

- Major: a caller must change something. Examples are a removed or renamed input or secret, a new required one, a new permission or trigger, or a changed default.
- Minor: a new input or behavior that needs nothing from an existing caller (`feat`).
- Patch: a fix that keeps the interface (`fix`).

```sh
git fetch --tags origin
git log --oneline "$(git describe --tags --abbrev=0 origin/main)..origin/main"
```

An updated action inside the workflow reaches callers only through a release, so release those too, as a patch if nothing else changed. The generated notes leave out `build` commits, so add the update to them by hand.

## Cut the release

1. Start from an up-to-date `main` whose last CI run passed:

   ```sh
   git switch main
   git pull --ff-only origin main
   gh run list --branch main --workflow ci.yml --limit 1
   ```

2. Create a signed, annotated tag and push only that tag:

   ```sh
   git tag -s vX.Y.Z -m vX.Y.Z
   git push origin refs/tags/vX.Y.Z
   ```

3. Write the release notes and create the GitHub release from the tag:

   ```sh
   notes=$(mktemp)
   GITHUB_TOKEN="$(gh auth token)" uv run --locked git-cliff --latest --strip all > "$notes"
   gh release create vX.Y.Z --verify-tag --title vX.Y.Z --notes-file "$notes"
   ```

   The notes open with the line callers pin, which names the tag's commit SHA. Read them before running `gh release create`, and say at the top what a caller must change.

## No floating major tag

There is no `v1` tag that moves to each new release. The workflow runs with a write token and the caller's App key, so a moved tag would run new code with both in every repository that uses it, before anyone there reviewed the change.

## A published tag must not move

If a release is wrong, publish the next patch release. Moving or deleting a published tag would make the version comment in callers' pins name a commit other than the one they run.
