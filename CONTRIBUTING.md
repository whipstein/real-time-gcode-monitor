# Contributing

Thanks for helping with Real-time G-code Monitor. Issues and pull requests are welcome.

## Making changes

1. Edit the files in `src/` (never edit `dist/orca_playback.py` by hand; it is generated).
2. Rebuild: `npm install` once, then `python3 build.py`.
3. Run the tests: `test/run_all.sh`.
4. Commit your changes together with the rebuilt `dist/orca_playback.py`.

To work on the Live tracker with a recorded print, turn on **Record Live debug data** in Options during a print and run `node tools/replay_debug.js LOG --layers` (the G-code is optional) on the saved `rgp-debug-*.jsonl.gz` (see the README). It runs the log through `src/core.js` offline, so a change to the tracker can be compared on the same print before it is tried on a printer.

To try a build in OrcaSlicer next to the published plugin, run `python3 build.py --local` and install `dist/orca_playback_local.py` once; after that `python3 tools/deploy_local.py --build` updates the installed copy in place and a right-click **Reload** in the Plugins window loads it (see the README): it has its own plugin name, tab and capture step (see the README) and is not committed.

The local build's number is written by hand in `src/local_build.txt`, like the version in `src/changelog.json`: raise it whenever the code changes, so a number always names one state of the code. Building only reads it and never changes it.

See the Development section of [README.md](README.md) for what each file does.

## Commit messages

Use [Conventional Commits](https://www.conventionalcommits.org/) titles: `type: short description`, lower case, no version numbers.

| type | for |
|---|---|
| `feat` | a new feature users can see |
| `fix` | a bug fix |
| `perf` | faster or lighter, same behaviour |
| `refactor` | code changes that change no behaviour |
| `test` | tests only |
| `docs` | README, CONTRIBUTING, comments |
| `ci` | GitHub Actions workflows |
| `build` | build.py, package.json |
| `chore` | anything else, including releases (`chore: release v1.5.0`) |

Examples: `feat: colour by fan speed`, `fix: playback ran too fast after bed leveling`.

## Releases: changing the version releases it

**A push to `main` that changes `"version"` in `src/changelog.json` publishes that version.**
GitHub Actions then creates the GitHub release `v<version>` (with the `RELEASE_TOKEN` secret; without it, create the release by hand) and uploads the plugin to its Orca Cloud listing (once `ORCA_CLOUD_PUBLISH_URL` is set), where users get it as an update.
Commit messages play no part in this; pushes that leave the version alone never release anything.

- The release notes come from that version's entry in `src/changelog.json`.
- A release is refused if the version already has a release, is not higher than the latest one, has no changelog entry, or `dist/orca_playback.py` was not rebuilt.

To release:

1. Add an entry at the top of `src/changelog.json` with a higher version and short, user-facing notes, and set `"version"` at the top of the file to the same number:
   ```json
   { "version": "1.5.0", "date": "2026-10-20", "changes": ["Short description of what changed"] }
   ```
2. Run `python3 build.py`.
3. Commit (`chore: release v1.5.0`, or together with the change itself) and push to `main`.

To try a build before publishing it, leave the version alone while you work, and bump it only when you are ready.
If a version was bumped but not released, open **Actions → Release on push → Run workflow** to release it.

Pull requests: a merged pull request that changes the version releases it, so only maintainers should bump the version.
Pushes to forks don't release anything: they don't have the repository's `RELEASE_TOKEN` secret, and Orca Cloud only accepts uploads from this repository.

Full details, including the one-time setup, are in the Releasing section of [README.md](README.md#releasing).
