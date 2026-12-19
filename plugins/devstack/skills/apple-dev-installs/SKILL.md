---
name: apple-dev-installs
description: Install the user's iPhone, iPad, Apple Watch, Apple TV or Mac app on their own devices, by cable or Wi-Fi, through a script in the repo. Use when the user wants to run their app on a real device, or pastes a device install or Developer Mode error. For TestFlight, use apple-testflight.
user-invocable: false
---

# Apple dev installs

Install the project's Apple apps on the user's devices with `scripts/install-dev.sh`.

- **No script:** write it, run it until the install works, open a PR.
- **Script exists:** run it. If the fix is in the repo, fix, rerun and open a PR. If it's on the device or in Xcode, tell the user and wait.

## Checks

- **Team:** `defaults read com.apple.dt.Xcode IDEProvisioningTeamByIdentifier`. No team: **Team** in `references/one-time-setup.md`. Project's `DEVELOPMENT_TEAM` empty: copy a `teamID` from there.
- **Devices:** `xcrun devicectl list devices --json-output <file>` gives `hardwareProperties.platform`, `connectionProperties.transportType` and `pairingState`, `deviceProperties.developerModeStatus`. A target's device missing, unpaired or without Developer Mode: its section in `references/one-time-setup.md`.

## The script

Per scheme (all by default): pick the platform's device, wired before Wi-Fi; `xcodebuild build -destination 'platform=<platform>,id=<id>' -derivedDataPath build/dev -allowProvisioningUpdates`; `xcrun devicectl device install app`, then `device process launch`. An embedded Watch app comes with the iPhone app. Settings at the top; one `==> <scheme>: <step>` line per step, the rest to `build/dev/install.log`; exit non-zero on failure.

If it fails, read `references/troubleshooting.md`.
