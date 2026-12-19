# Troubleshooting

- **"You do not have required contracts":** the user accepts the latest agreement in App Store Connect → Business.
- **"Redundant binary upload":** `CFBundleVersion` isn't `$(CURRENT_PROJECT_VERSION)`, or something overrides it.
- **Version must be higher than the approved one:** raise `MARKETING_VERSION`; ask which number.
- **"Cannot determine the Apple ID from Bundle ID":** no record, or the platform isn't added to it.
- **Missing purpose string (ITMS-90683):** add that key to `Info.plist`. HealthKit needs both `NSHealthShareUsageDescription` and `NSHealthUpdateUsageDescription`.
- **Cloud signing errors:** the user's role is below Admin, or Xcode isn't signed in to the paid team.
- **Archive has no app:** `SKIP_INSTALL = YES` on the app target; it belongs on frameworks only.
- **TV archive won't sign (no Apple TV registered):** use `:unsigned` in the script, then check entitlements survived: `codesign -d --entitlements - <exported .app>`.
- **"Multiple commands produce …":** a code-generating Swift package plugin built for both iPhone and Watch. Run the generator before building, into a git-ignored folder; don't split the apps.
- **"Missing Compliance" in App Store Connect:** answer "None of the algorithms mentioned above" for standard HTTPS, and set `ITSAppUsesNonExemptEncryption = NO`.
- **Build not offered after a device OS update:** force-quit TestFlight; it caches the OS version.
- **Moved from separate records to one:** the Watch and TV apps count as new; delete the old ones from the devices.
