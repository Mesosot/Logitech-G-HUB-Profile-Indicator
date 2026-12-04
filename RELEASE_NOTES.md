# Logitech G HUB Profile Indicator 1.0.7

One-click updates now download, verify, install and restart inside the app.

## Changes

- Remove the browser/manual-download fallback from the Update button.
- Update a Windows EXE in its current folder. A Python source run instead installs the verified Windows app into `%LOCALAPPDATA%\GHubIndicator\app` and starts it automatically, preserving Python/source files.
- Close the current app only after the installer is ready. Download/preparation failures keep it open and allow retry.
- Recover final update status from older helpers when a Windows file lock prevented one status record from being replaced; retry brief sharing locks in new helpers.
- Give helpers and restarted apps a fresh PyInstaller runtime so they can run after the old app closes.
- Preserve position, preferences and launch options. Move a matching enabled source startup registration only after a healthy launch; keep startup opt-out and later user changes.
- Keep backup/recovery behavior and all download/checksum/archive/version checks.

## Upgrade

In your installed Windows app, open **ⓘ → Check for updates → Update**. It should offer **1.0.7**, download and verify the files, close the old app and start the new version automatically.

Older source copies that still contain the manual-download fallback need this release once before they can use the new source-to-Windows flow.

For a fresh manual installation, extract **Logitech-G-HUB-Profile-Indicator-Windows-x64.zip** and run **GHubIndicator.exe**. Keep Logitech G HUB running. Python and administrator rights are not required.

## Limitations

The app remains unsigned, so Windows SmartScreen may warn about an unknown publisher. This release does not change Windows security settings. File locks or an unresponsive process can prevent replacement/recovery; the app reports the failure and retains available backups. G HUB detection remains read-only and uses a private, unofficial local interface.

## Verification

**167 tests passed.** Isolated packaged Windows checks completed both update-in-place and source-to-Windows installation through actual helpers, replacement and a restarted initialized overlay. Preferences, position and launch options were preserved. Release transport/device responses were fixtures; native process/file operations and app update handlers were real. A separate Python/Tk recovery check continued successfully after its frozen helper exited. See [VERIFICATION.md](VERIFICATION.md).
