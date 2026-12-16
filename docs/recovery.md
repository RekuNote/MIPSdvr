# Recovering the development project

A recovery copy belongs on a developer-owned USB, separate from the public
Media Creation Tool. Keep its `private` directory private. Never embed it in
the MCT, commit it, or upload it as a release asset.

The recovery set needs:

- A Git bundle with all branches/tags, plus the exact release source tree.
- The factory payload, installer resources, Desktop fonts and extraction tools.
- The verified user-supplied Premiere VHD, kept as a private input.
- The Ed25519 release-signing key and its public verification key.
- The published MCT, release manifest, build reports and SHA-256 inventory.
- Build instructions, SDK versions and scripts sufficient to reproduce the build.

To recover on Windows, clone the Git bundle, install Git, Python 3.12+,
PowerShell 7 and the .NET 9 SDK. Restore the private factory/build inputs to
their documented directories. Debian or WSL provides the Linux build and
verification tools; native adapters must use the complete source manifest.
Do not substitute a short adapter build that omits native integration modules.

`media-creation-tool/build-desktop-bundle.ps1` builds the asset-free Desktop
template using the original supplied Helvetica Roman/Bold pair and 7-Zip.
`media-creation-tool/assemble-release.py` assembles reviewed source over the
verified factory seed and signs its software update. Supply the private key
with `--key`, outside the public payload directory. Choose a new sequence.
Publish the MCT with `dotnet publish -c Release -r win-x64 --self-contained true
-p:PublishSingleFile=true -p:EnableCompressionInSingleFile=true`.

Before publication run `--verify-bundle`, generate and verify a personal
Desktop using a supported user-supplied VHD, verify the update signature, and
audit the actual embedded resources. Fresh factory storage must be empty,
including unused SQLite pages. The application archive may contain code and
release resources, but no credentials, channels, playlists, client pairings,
accounts, personal settings, SSH keys, developer Git metadata or runtime data.

A new laptop must authorize GitHub as the release owner's account. GitHub
login tokens and machine-specific SSH/DPAPI secrets are not release inputs.
If the original release-signing key is lost, keep a replacement private key
in the recovery set. Publish its public key fingerprint and explain that
older installations must explicitly trust it before applying a new update;
a replacement key cannot create signatures trusted by the lost key.
