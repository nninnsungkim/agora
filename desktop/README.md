# Agora desktop release

First target: a free invited launch from company-hosted downloads, in
English and Korean. Initial verification targets are Windows 11 x64 and
Apple silicon on macOS 14 or newer. The workbench produces interactive
web projects inside Agora. Saved conversation plans and completed
project versions live in the parent account on the server.

## Windows test installer

Run the existing local account server on port 18076. From this directory
using Node 22.12 or newer:

```sh
npm ci
node node_modules/electron/install.js
npm run build:local
```

Open the installer under `artifacts/native-desktop/local`. The local
edition uses its own identifier, runs only against this PC's localhost
service, and has no update feed. It is unsigned. The end user's build
ships Chromium and does not ask for Node, Codex or provider credentials.

## Signed release candidates

Run the same dependency installation on each target machine. Supply the
permanent HTTPS origin in `AGORA_DESKTOP_ORIGIN`, a company-owned reverse
DNS identifier in `AGORA_DESKTOP_APP_ID`, and the same host's
`/downloads/` feed in `AGORA_DESKTOP_UPDATE_URL`. Give the Windows
machine its Authenticode signing identity and matching
`AGORA_WINDOWS_PUBLISHER`. Give the Mac its Developer ID Application
identity and a notary profile or supported App Store Connect API
credentials. Keep signing material outside the repository.

```sh
npm run build:release
```

The Windows build produces an NSIS installer. The Mac build produces a
DMG and an update ZIP for the host architecture. Bump the version in
`package.json` and refresh its lock when making a release. The
configured generic feed checks for updates. The Help menu opens the
download page, where the parent can choose when to install. Live
recordings never trigger an automatic application restart.

Before uploading, verify the Windows installer and installed executable
with `Get-AuthenticodeSignature`. On Mac verify the app with
`codesign --verify --deep --strict`, `xcrun stapler validate` and
`spctl --assess --type execute`. Stage signed binaries and feed metadata
together. Verify both signed upgrades on clean machines with a saved plan
and versioned project before changing the public links. Roll back the
downloads to the last verified installers and feed metadata if needed.
Keep the compatible server build and review its data migration before
rolling that back.

See [account hosting](../deploy/accounts/README.md) for HTTPS, consent
admission, provider limits, data retention and restore. Before launch,
check live audio permissions and disconnections, sleep and wake, a
15-minute conversation, and the two-day project flow on actual Macs and
Windows PCs. Use synthetic families until the real-family approvals
are in place.
