# Logitech G HUB Profile Indicator 1.0.5

Live colored DPI, double-click access to G HUB, larger closed text, an information panel and optional GitHub updates.

## New since the last public release (1.0.3)

- Active DPI and its matching G HUB stage color appear beside the profile and refresh about once a second, including custom value edits without a profile change.
- Persistent sensitivity locks and reported DPI Shift are respected; unavailable readings clear an old number.
- Double-click the overlay to open or reveal the installed G HUB window.

- Closed caption uses 12px bold text in a wider pill; the G center stays at its saved position.
- Click **ⓘ** while expanded for the version, owner **Mesosot**, GitHub link and update controls.
- Automatic metadata checks run at startup and every six hours, with a toggle and manual check button.
- A newer stable release enables **Update**. Download/verification and installation start only when pressed; older published versions never downgrade a newer local app.
- Verified downloads use GitHub asset digests and ZIP/EXE SHA-256 checksums. A helper retains a backup, restarts the app and attempts rollback if startup fails, preserving settings and startup registration.

## Run and upgrade

Extract the portable ZIP and run **GHubIndicator.exe** with G HUB running. For a manual upgrade, quit the old indicator and replace its EXE in the same folder. Python and administrator rights are not required.

Profile/DPI remain read-only. Update checks contact GitHub without sending profile or device data. The local G HUB interface is private and unofficial; onboard/unsupported DPI states remain unverified. The EXE is unsigned. A process holding a Windows file lock can prevent replacement or rollback; the backup is retained and the failure reported.

## Verification

126 automated tests passed. Isolated native Windows fixtures exercised file-lock/process waiting, replacement/restart and failed-start rollback. A real GitHub release download passed all digest, archive and EXE checks. Native UI inspection verified the larger label, owner/link/version panel and live update-check status. During validation, the checker correctly declined the older public v1.0.3 release. Equal and older versions never enable Update.
