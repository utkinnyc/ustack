---
name: apple-testflight
description: Upload the user's iPhone, iPad, Apple Watch, Apple TV or Mac apps to TestFlight, and submit them to the App Store when asked. Use when the user wants to release to TestFlight or the App Store, asks about App Store Connect or bundle IDs, or pastes an archive or upload error. For installing on their own device, use apple-dev-installs.
user-invocable: false
---

# Apple TestFlight

Upload every platform of the project's Apple apps with `scripts/testflight.sh` in the app's repo. An upload reaches every internal tester, so upload only when the user asked to release.

- **No script:** run the checks below, copy `references/testflight.sh` to `scripts/`, fill in its top block (`PRECHECK` runs the tests first, cheaper than macOS CI), git-ignore `/build/`, run it.
- **Script exists:** clean tree on the branch to ship (ask before shipping uncommitted changes), run it.

Run: `set -o pipefail; scripts/testflight.sh [scheme…] 2>&1 | grep -E "==>|error:|EXPORT (SUCCEEDED|FAILED)"` (without `pipefail`, a failed upload looks like success). Report the schemes and build number; builds appear in TestFlight after 10–30 min. If it fails, read `references/troubleshooting.md`.

## Checks (first time)

Run them all, then give the user one list of what to do from `references/one-time-setup.md`.

- **Paid team:** in `defaults read com.apple.dt.Xcode IDEProvisioningTeamByIdentifier`, the project's `DEVELOPMENT_TEAM` has `isFreeProvisioningTeam = 0`. Otherwise: **Membership**.
- **App record** for the bundle ID, with every platform added: ask the user. Missing: **App record**.
- **Bundle IDs:** one for every platform (the Watch app's is `….watchkitapp`), permanent after the first upload. Ask before splitting them.
- **Each target:** a 1024 icon without transparency (TV also needs Top Shelf images; `designstack:app-icons`), a usage string for every permission, `ITSAppUsesNonExemptEncryption = NO` if only standard HTTPS, `CFBundleVersion = $(CURRENT_PROJECT_VERSION)`, App Sandbox for Mac.

After the first upload: **Testers** in `references/one-time-setup.md`. For App Store submission, read `references/app-store.md`.
