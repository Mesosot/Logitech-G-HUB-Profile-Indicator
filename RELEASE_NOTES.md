# Logitech G HUB Profile Indicator 1.0.3

Fix startup entries that still point to a deleted copy after moving the app. The **Run at Windows startup** checkbox enables or disables automatic sign-in launch. A manual launch repairs an existing enabled entry to the current EXE, while an absent entry remains disabled.

## Download and run

Extract the portable ZIP and run **GHubIndicator.exe**. Keep Logitech G HUB running in the background. Python and administrator rights are not required.

For an upgrade, quit the old indicator first and replace the EXE in its existing folder. The executable name, saved preferences and startup registration remain compatible.

## New since the last public release (1.0.1)

- A custom glass **G** icon for the notification area, window previews and executable.
- The **G** circle keeps its size and screen center while the information panel opens and closes around it, including near monitor edges.
- Dragging an expanded or partly animated panel preserves that same center on collapse and restart.
- Repair an existing startup entry after moving the app.
- Clearly labeled **Run at Windows startup** menu checkbox, with registration checked after changes.
- Automatic launches use `--startup` and do not rewrite their Run entry.
- Keep the selected position even if a monitor is temporarily missing at sign-in; restore it when the monitor becomes available.
- Dragging the temporary overlay saves the new choice.

Hover or click to expand for **10 seconds**. Profile changes automatically expand for **5 seconds**. Right-click the overlay for its menu; double-click the G tray icon to hide/show it.

## Detection and appearance limits

Reads the effective software profile directly from G HUB's verified private local interface. This is not an officially supported Logitech API, and future G HUB updates may require compatibility changes. Onboard hardware settings are not independently verified. Exclusive-fullscreen games may cover the overlay.

The glass finish is a custom alpha-transparent visual treatment, not Apple's system material or live desktop blur. The executable is unsigned.

Source, tests, setup/build instructions and license notices are included in the project. This independent utility is not affiliated with or endorsed by Logitech.

## Validation

58 automated tests passed. The installed Windows app was also launched using the exact registered startup command and restored its saved position. A full Windows sign-out/reboot was not performed.
