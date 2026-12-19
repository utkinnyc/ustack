# One-time setup

The user does these steps. Give them only the sections needed, as one list, and wait.

## Membership

TestFlight needs the paid Apple Developer Program ($99/year). Check at developer.apple.com/account → Membership, or enrol at https://developer.apple.com/programs/enroll/ (approval takes up to 48 hours). Then accept any pending agreement in App Store Connect → Business.

## App record

App Store Connect → Apps → **+** → New App. Give the user a table: platform, name (unique on the store, max 30 characters), bundle ID, SKU (any internal ID).

- Bundle ID not in the dropdown: run one archive with `-allowProvisioningUpdates` so Xcode registers it, then refresh.
- Each extra platform (TV, Mac, Vision Pro): the app → **+** next to the first platform, before uploading that build.
- Records with builds can't be deleted; don't create extras.

## Testers

TestFlight tab → **+** next to Internal Testing → a group with automatic distribution on → add themselves. Then install the TestFlight app on each device with the same Apple ID; later builds arrive automatically.
