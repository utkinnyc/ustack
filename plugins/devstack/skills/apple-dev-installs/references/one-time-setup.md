# One-time setup

The user does these steps. Give them only the section needed and wait.

## Team

Xcode → Settings → Accounts → **+** → their Apple ID (a free one works). Then copy its `teamID` into the project as `DEVELOPMENT_TEAM` (in `project.yml` for XcodeGen).

## iPhone / iPad

1. Plug in, unlock, tap **Trust**.
2. Settings → Privacy & Security → **Developer Mode** on (it appears only after step 1; the device restarts).

After this, it can also install over the same Wi-Fi.

## Watch

Set up its iPhone first and keep it connected.

1. Xcode → Window → Devices and Simulators; trust the Mac on the watch.
2. Watch: Settings → Privacy & Security → **Developer Mode** on.

The first install takes 5–10 min.

## TV

1. Same Wi-Fi as the Mac. TV: Settings → Remotes and Devices → Remote App and Devices.
2. Xcode → Window → Devices and Simulators → the TV → **Pair**, enter the code.
3. Turn on Developer Mode if asked.
