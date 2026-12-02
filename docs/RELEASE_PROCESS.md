# Release process

## Automated tagged builds

Pushing a tag matching `vMAJOR.MINOR.PATCH` starts `.github/workflows/package.yml`. The tag must match both `src-tauri/Cargo.toml` and `src-tauri/tauri.conf.json`; update those version fields together before tagging. The workflow can also be run manually with a release tag and platform selection to retry packaging from the current branch and attach installers to an existing release without moving its tag. A platform-specific run publishes only that platform's installer assets; run `all` for the complete matrix.

The workflow first runs Python, React, site-selector, Rust, and release metadata checks. Native jobs stage Poppler/Tesseract, build Windows x86_64 NSIS, Linux x86_64 `.deb` and AppImage, and macOS Apple Silicon `.dmg` packages, then upload stable filenames. Separate hosted runners install each package, exercise bundled PDF extraction/OCR and runtime discovery, and check data retention. Windows checks verify signatures when the Windows signing secrets are configured; an unsigned build skips only those checks. macOS checks verify the Developer ID signature and notarization when the `APPLE_*` secrets are configured. Without them the macOS app and its bundled tools are signed ad hoc, the Gatekeeper and notarization checks are skipped, and the release notes tell users how to open an unnotarized app. Publication waits for every smoke check.

The marketing site reads the latest published GitHub Release and matches its assets by those stable filenames. A release only becomes downloadable there after publication.

## Creating a release

1. Update the version in `src-tauri/Cargo.toml` and `src-tauri/tauri.conf.json` to the same stable version.
2. Update `CHANGELOG.md` and review the runtime, dependency, and licensing notes.
3. Run Python, frontend, and Rust checks locally. Check the Pages download selector with `node --test site/scripts/downloads.test.mjs`.
4. Commit and push the changes, then create and push the matching annotated tag, for example `v0.2.0`.
5. Wait for the complete **Build and publish desktop releases** workflow. Review all installer files, SBOMs and checksums on the created release and confirm the site reflects the release.
6. Spot-check provenance: download one installer and run `gh attestation verify <file> --repo <owner>/Sonara`. It must report the `package.yml` workflow and the tag's commit. Every file in the release (installers, `*.cdx.json` SBOMs, `SHA256SUMS-*.txt`) is attested, so the checksum files are signed through their attestation as well.

Do not delete or replace an existing release tag to retry a failed build. Correct the underlying failure and use a new version tag after review.

## Signing, notarization, and release gate

These GitHub Actions repository secrets are optional; without them the platform's build is published unsigned, with a notice in the release notes:

- `SONARA_WINDOWS_PFX_BASE64`: base64 encoded Windows Authenticode PFX certificate. Certificate authorities no longer issue exportable keys, so a hosted service (SignPath Foundation, Certum, Azure Trusted Signing) would replace this step when Windows signing is added.
- `SONARA_WINDOWS_PFX_PASSWORD`: PFX password.
- `APPLE_CERTIFICATE`: base64 encoded Developer ID Application certificate in `.p12` format.
- `APPLE_CERTIFICATE_PASSWORD`: `.p12` password.
- `APPLE_SIGNING_IDENTITY`: Developer ID Application identity name.
- `APPLE_ID`, `APPLE_PASSWORD`, and `APPLE_TEAM_ID`: Apple notarization credentials (use an app-specific password).

With the Windows secrets, the Windows job signs the frozen Python runtime and staged native tools, and Tauri signs the app and NSIS installer; without them the installer is published unsigned, the install check skips its signature checks, and the release notes tell users how to get past SmartScreen and verify the download (checksums, `gh attestation verify`). With the Apple secrets, Tauri signs and notarizes the macOS app and disk image; without them the macOS image is ad hoc signed and published unnotarized, with a notice in the release notes. The release job refuses publication if the Windows certificate is set without its password, or if the Apple secrets are only partly set. No signed/notarized release or successful clean-runner execution has been observed yet.

Tag pushes and manual runs default to the `unix` target (Linux plus macOS Apple Silicon). Use `target=all` to add the Windows installer (or `target=windows` to add it to an existing release); it has passed its clean-runner install check but has not yet been run by a person on Windows. `workflow_dispatch` requires an existing tag and builds that tag's commit. Reruns overwrite assets (`--clobber`) and write a per-target `SHA256SUMS-<target>.txt`.

Windows Poppler is pinned and hash-checked. Windows Tesseract (5.5.5) and its DLLs come from MSYS2 packages pinned in `packaging/windows-tesseract.lock.json`; see `packaging/THIRD_PARTY_RUNTIME.md`. Before a release, run `python packaging/windows_tesseract_lock.py --check` to see whether MSYS2 has moved on, and if it has, regenerate the lock and review its diff. SBOMs are generated (`packaging/generate_sbom.py`), and the Rust crate licences are inventoried and checked (`packaging/rust_licenses.py`).

## Updates

Sonara has no updater; users install a new version over the old one, and their library, settings and positions are kept (each install check verifies this). An automatic updater was investigated and deliberately not added:

- `tauri-plugin-updater` verifies each update with a minisign key whose public half is compiled into the app. Whoever holds the private key can push code to every installation, and losing it strands every installation on its current version. Before adding the plugin there must be: a key generated offline, a backup held outside GitHub, the private key only in the `release` environment (which has required reviewers), and a written rotation and revocation procedure.
- It would cover only some installs: on Linux it updates the AppImage but not the `.deb`, which belongs to the system package manager, and on macOS it needs a Developer ID signed build, which does not exist yet.
- If added, it should check only when asked (or with a setting that is off by default), show the version and release notes, and install only after the user agrees, from the GitHub Release whose files are attested.

Until then, the About section shows the installed version, and the Releases page is the update channel.

## Supported artifact matrix and limitations

The current workflow targets Windows x86_64, Linux x86_64, and macOS aarch64 (Apple Silicon). It does not build macOS x86_64 (Intel), Windows ARM64, or Linux ARM64. Intel Macs are not a supported target; the pinned onnxruntime also publishes no Intel macOS wheel. Hosted runner install checks are configured but must pass on CI; they do not replace tests on fresh end-user VMs.
