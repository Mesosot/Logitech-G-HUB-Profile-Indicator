# Logitech G HUB Profile Indicator 1.0.6

Fix DPI remaining blank after Windows/G HUB startup, even while the profile name continues to work.

## Fixed

- Recognize G HUB's successful typed DPI Shift response when it omits `enabled`. The installed G HUB interface treats this as inactive Shift; the indicator now matches that behavior.
- Display the resolved mouse card's live `activeDpi` and matching stage color, refreshing when the number changes without a profile change. Factory/default DPI is never used as a fallback.
- Preserve enabled DPI Shift handling and reject malformed or unrecognized responses. Recover when G HUB or the mouse becomes available after the indicator starts.

## Update from 1.0.5

Open the indicator, click **ⓘ**, then **Check for updates**. When **1.0.6** appears, press **Update**. The app verifies the download, keeps a backup and restarts, preserving your selected position, preferences and startup option.

For a manual installation, extract **Logitech-G-HUB-Profile-Indicator-Windows-x64.zip** and run **GHubIndicator.exe** with G HUB running. Python and administrator rights are not required.

## Limitations

Profile/DPI reads remain read-only. The G HUB local interface is private and unofficial. Onboard hardware, multiple active mice and unsupported sensitivity formats remain unverified. A one-second poll can miss a short DPI Shift press. The executable is unsigned; file locks can prevent replacement or rollback, in which case the backup is retained and the failure reported.

## Verification

**132 tests passed**, including six new regressions for startup responses, late mouse detection, live edits, Shift activation/release and malformed data. The corrected read-only reader captured real DPI changes and matching colors in the existing post-boot G HUB session. A further Windows reboot was not performed. See [VERIFICATION.md](VERIFICATION.md) for details.
