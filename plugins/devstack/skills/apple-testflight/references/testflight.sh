#!/usr/bin/env bash
# Archive Apple apps and upload them to TestFlight.
#   scripts/testflight.sh              # every scheme in SCHEMES
#   scripts/testflight.sh MyApp        # just these
# Prints one "==>" line per step; full output goes to build/testflight-<build>/*.log.
# Works with macOS's built-in bash 3.2.
set -euo pipefail
cd "$(dirname "$0")/.."

# ---- edit these --------------------------------------------------------------------------
PROJECT="MyApp.xcodeproj"      # or leave empty and set WORKSPACE
WORKSPACE=""
# "scheme:platform" or "scheme:platform:unsigned"; platform is iOS, tvOS, watchOS, macOS or
# visionOS. "unsigned" lets the export sign for the App Store: use it for a TV app when no
# Apple TV is registered for development.
SCHEMES=(
  "MyApp:iOS"
  # "MyAppTV:tvOS:unsigned"
)
WATCH_IN=""                    # scheme whose archive must contain an embedded Watch app
PRECHECK=""                    # must pass before uploading, e.g. "swift test --package-path MyKit"
TEAM_ID="${TEAM_ID:-}"         # read from the project if not set
# ------------------------------------------------------------------------------------------

die() { echo "error: $*" >&2; exit 1; }

# Run a step with its output in a log; on failure show the log's errors and its path.
step() {
  local name=$1 log=$2; shift 2
  echo "==> $name"
  "$@" >"$log" 2>&1 || { grep -m 10 "error:" "$log" >&2 || true; die "$name failed; full log: $log"; }
}

build="$(date +%Y%m%d%H%M)"    # must be higher than every earlier upload
out="build/testflight-$build"
mkdir -p "$out"

if [[ -n $WORKSPACE ]]; then src=(-workspace "$WORKSPACE"); else src=(-project "$PROJECT"); fi

for want in "$@"; do
  [[ " ${SCHEMES[*]%%:*} " == *" $want "* ]] || die "unknown scheme '$want'; known: ${SCHEMES[*]%%:*}"
done
selected=()
for entry in "${SCHEMES[@]}"; do
  if (($# == 0)) || [[ " $* " == *" ${entry%%:*} "* ]]; then selected+=("$entry"); fi
done

if [[ -f project.yml ]]; then
  command -v xcodegen >/dev/null || die "project.yml found but xcodegen is not installed (brew install xcodegen)"
  step "xcodegen" "$out/xcodegen.log" xcodegen
fi
[[ -z $PRECHECK ]] || step "precheck: $PRECHECK" "$out/precheck.log" bash -c "$PRECHECK"

if [[ -z $TEAM_ID ]]; then
  TEAM_ID="$(xcodebuild "${src[@]}" -scheme "${selected[0]%%:*}" -showBuildSettings 2>/dev/null \
    | awk '$1 == "DEVELOPMENT_TEAM" {print $3; exit}')"
fi
[[ -n $TEAM_ID ]] || die "no Team ID: set DEVELOPMENT_TEAM in the project, or run with TEAM_ID=..."

# manageAppVersionAndBuildNumber defaults to YES, which lets Xcode replace our build number.
cat >"$out/export.plist" <<EOF
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
  <key>method</key><string>app-store-connect</string>
  <key>destination</key><string>upload</string>
  <key>teamID</key><string>$TEAM_ID</string>
  <key>manageAppVersionAndBuildNumber</key><false/>
</dict></plist>
EOF

for entry in "${selected[@]}"; do
  IFS=: read -r scheme platform flag <<<"$entry"
  sign=()
  [[ ${flag:-} == unsigned ]] && sign=(CODE_SIGNING_ALLOWED=NO)
  archive="$out/$scheme.xcarchive"
  apps="$archive/Products/Applications"

  step "$scheme: archive ($platform, build $build)" "$out/$scheme-archive.log" \
    xcodebuild archive "${src[@]}" -scheme "$scheme" -configuration Release \
      -destination "generic/platform=$platform" -archivePath "$archive" \
      CURRENT_PROJECT_VERSION="$build" ${sign[@]+"${sign[@]}"} \
      -allowProvisioningUpdates -skipPackagePluginValidation -skipMacroValidation

  ls -d "$apps/"*.app >/dev/null 2>&1 || die "$scheme archive has no app (SKIP_INSTALL = YES on the app target?)"
  if [[ $scheme == "$WATCH_IN" ]]; then
    ls -d "$apps/"*.app/Watch/*.app >/dev/null 2>&1 || die "$scheme archive has no embedded Watch app"
  fi
  # A fixed CFBundleVersion in an Info.plist silently ignores CURRENT_PROJECT_VERSION.
  for app in "$apps/"*.app "$apps/"*.app/Watch/*.app; do
    [[ -d $app ]] || continue
    plist="$app/Info.plist"; [[ -f $plist ]] || plist="$app/Contents/Info.plist"  # macOS
    v="$(/usr/libexec/PlistBuddy -c 'Print :CFBundleVersion' "$plist")"
    [[ $v == "$build" ]] || die "$(basename "$app") has build $v, not $build: set CFBundleVersion to \$(CURRENT_PROJECT_VERSION)"
  done

  step "$scheme: upload" "$out/$scheme-upload.log" \
    xcodebuild -exportArchive -archivePath "$archive" \
      -exportOptionsPlist "$out/export.plist" -exportPath "$out/$scheme" -allowProvisioningUpdates
done
echo "==> Uploaded build $build. It appears in TestFlight after 10-30 min of processing."
