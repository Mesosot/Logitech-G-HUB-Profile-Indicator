# Changelog

## 1.0.7 — 2026-12-04

- Remove the Update button's browser/manual-download fallback. Every update click now downloads and verifies the release inside the app.
- For a Python source run, install and launch the verified Windows app in `%LOCALAPPDATA%\GHubIndicator\app` without replacing Python or editing source files. Existing Windows app installs continue to update in their current folder.
- Wait for installer readiness before closing the current app, then confirm that the updated app initialized. Keep the current app open when download/installer preparation fails, and preserve retries.
- Retry brief Windows status-file sharing locks, and read either matching final result from older helpers so a successful restart does not leave the old pending status displayed.
- Start helpers and restarted apps with PyInstaller's supported fresh-runtime setting so they can outlive the old one-file process.
- Relaunch a recovered Python source app using its own DLL/Tcl/Tk runtime paths, preserving unrelated environment settings.
- Preserve preferences, position and launch options. Migrate a matching enabled source startup entry only after successful launch, preserving startup opt-out and intervening user changes.
- Add real packaged download/install/restart checks and regression coverage for source migration, helper failure, rollback and startup registration.

## 1.0.6 — 2026-12-02

- Fix a blank DPI caption after Windows/G HUB startup when the successful DPI Shift response contains only its state-type marker and omits `enabled`.
- Match the verified G HUB UI behavior for this response: use the resolved mouse card's live `activeDpi` unless Shift is enabled, keeping its matching stage color. Never substitute default DPI.
- Continue refreshing changed DPI values without a profile change, including recovery when a mouse appears after the indicator starts.
- Keep malformed or unknown Shift responses unavailable rather than guessing a value; explicit enabled Shift still uses the card's shift DPI.

## 1.0.5 — 2026-12-02

- Enlarge the closed profile/DPI caption to 12px bold in a wider pill, preserving the chosen G center.
- Add an information icon with version, owner **Mesosot**, GitHub link and update controls.
- Check stable GitHub releases at startup and every six hours, with an automatic-check toggle and a manual check button.
- Show **Update** only for a newer release and download only after it is pressed. Older releases never replace a newer local build.
- Verify GitHub digests, ZIP/EXE SHA-256 checksums, archive paths, Windows x64 headers and a newer executable version.
- Restart through a verified helper copy, preserving preferences/startup and a previous-version backup. Attempt rollback if the new app fails to initialize; retain the backup if a file lock prevents restoration.

## 1.0.4 — 2026-12-01

- Display the sensitivity reported by G HUB beside the profile name, with the device's matching DPI-stage color.
- Respect locked persistent mouse settings and the temporary DPI Shift state; never substitute a device's factory/default DPI for its reported active value.
- Keep the profile visible if DPI is unavailable. Hide stale DPI readings on disconnect and show unavailable state for unsupported or ambiguous mouse configurations.
- Double-click the overlay to open or reveal the installed Logitech G HUB window; add the same action to its menu.
- Recognize double-clicks across moving overlay child controls without treating a drag as a launch.

## 1.0.3 — 2026-11-29

- Repair an existing enabled startup registration on a manual launch after the app has moved, instead of leaving Windows pointing at a deleted EXE.
- Label the menu checkbox **Run at Windows startup** and verify its registered state after toggling it.
- Mark automatic launches with `--startup` and avoid repairing the Run entry while Windows is processing logon.
- Preserve startup opt-out when no registration exists.
- Keep the selected position if a monitor is missing or connects late; use a temporary visible position and return to the chosen spot when that monitor becomes available.
- Preserve a new user-selected position when dragging the temporary overlay.

## 1.0.2 — 2026-11-27

- Replace the generic information icon with a custom glass **G** in the notification area, window previews and executable.
- Keep the **G** circle and letter at the same screen position and size throughout expansion and collapse.
- Expand the profile information around that fixed center, adapting the layout near screen edges.
- Preserve the G center when dragging an expanded or partially animated panel, including a panel clamped at a monitor edge.
- Keep existing saved positions compatible and add regression checks for glyph rendering, edge dragging and native icon cleanup.

## 1.0.1 — 2026-11-27

### Added

- Rename the app to **Logitech G HUB Profile Indicator**, including its window, tray identity and Windows file properties.
- Add an opt-in **Start with Windows** checkbox that can be enabled or disabled without administrator rights.
- Introduce a compact **G** circle with a tiny live profile caption underneath; long names expand to their full label.
- Automatically expand for **5 seconds** when the active profile changes, restarting the preview for each new change.
- Expand on hover or click for **10 seconds**, with manual expand/collapse controls.

### Improved

- Add a liquid-glass-inspired dark finish with antialiased translucent edges, fine rims, highlights and soft shadows.
- Use smooth, damped morph animations and cache artwork to avoid unnecessary idle redraws.
- Keep tray-hidden overlays hidden and defer profile-change previews while dragging or using the menu.
- Preserve the existing executable name and settings location for upgrades and startup compatibility.

### Fixed

- Fix the overlay jumping back to an old position after dragging, expanding or collapsing.
- Preserve the last dragged compact anchor even when dragging during an animation.
- Prevent screen-edge clamping from changing the saved position.
- Support placement on monitors to the left of or above the primary screen.
- Show an unavailable caption when the live connection is lost instead of retaining a stale name.

### Validation

- Reader, startup, UI, glass rendering and position-regression tests are included.
- Native Windows checks verified five-second change previews, saved drag placement and stable GDI resource counts.

## 1.0.0

- Read the live effective software profile directly from the running G HUB agent.
- Movable always-on-top overlay with saved position.
- Optional native Windows tray icon and profile-change notifications.
- Visible unavailable state and automatic reconnection.
- Read-only application-name lookup with SQLite WAL support.
- Portable Windows x64 executable and runnable Python source.
