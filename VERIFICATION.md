# Verification

## Version 1.0.3 checks

- All **58 automated tests passed**, including startup path repair with custom arguments retained, opt-out preservation, isolated registry enable/disable through the actual menu, marked logon launches without Run writes, monitor-query failures and restoration after a late monitor connection.
- The installed EXE was upgraded in place to **1.0.3**. Its stale startup registration pointed to a deleted prior installation; a manual launch repaired it to the current installed EXE with correct quoting and `--startup`.
- The app was closed cleanly, then the exact registered startup command was launched. The new overlay returned to the selected multi-monitor position; the saved position and startup entry remained unchanged.
- A complete Windows sign-out/reboot was not performed. The registration command and resulting installed UI were tested directly without restarting the user's PC.

## Version 1.0.2 checks

- All **41 automated tests passed**, including G ink size/center through morph frames, label separation from G at 27 edge placements, saved-center restoration at monitor borders, odd-width side-layout stability, dragging during animation and existing reader/startup behavior.
- The actual per-pixel-alpha Windows overlay kept the G center fixed over **181 native-window frame checks**, including left-edge clamping and a drag during expansion followed by collapse and save.
- The custom native tray icon was exercised through creation, Explorer restart handling, startup failure and cancellation. Forty create/destroy cycles preserved GDI and USER resource counts.
- The packaged EXE includes the G icon and correct 1.0.2 Windows version properties; its diagnostic read returned **Desktop: Default** directly from the running G HUB agent with exit code 0.

## Release 1.0.1 checks

- 29 automated tests cover live-response parsing, read-only catalog access, startup registration in isolated test keys, island timers, caption updates, glass alpha rendering, drag/animation races, edge placement and negative-coordinate monitors.
- Native Windows checks verified the five-second preview, stable GDI handle counts, and return to the last dragged anchor through repeated open/close cycles.
- Manual hover/click timeout remains ten seconds; automatic profile-change previews remain five seconds.
- The public product identity and Windows version resource are Logitech G HUB Profile Indicator 1.0.1.

## Original release checks

Tested on the current Windows 11 x64 PC, Python 3.12.10, G HUB agent **2026.7.1011216**.

## Passed

- Live direct-agent read matched G HUB's visible **Desktop: Default** header.
- Continuous direct-agent reads captured **Desktop: Default → client: Tibia → Desktop: Default** across application focus changes. The two profiles had different live effective-profile IDs.
- The packaged EXE ran its diagnostic command successfully with exit code 0 and read the running G HUB state.
- The packaged EXE's actual UI was visually inspected: correct live label, no clipping, readable compact dark layout and functioning control menu. For inspection, the hidden QA switch added a normal window frame around the same overlay content.
- Native Windows tray creation, tooltip update and clean deletion were exercised successfully.
- A source UI integration check passed live-state display, native tray initialization, hide/show, disconnect clearing an old profile, reconnect to a different profile, and saved window position. That check injected deterministic agent responses to test failure/recovery without stopping the user's G HUB.
- Eight automated reader tests passed: committed WAL reading, profile identity from the live response, localization/missing catalog, malformed schema, onboard warnings, rejecting non-allowlisted queries before transmission, GET-only request/response handling, and rejected-query errors.
- Build warnings were reviewed: missing modules were optional/platform-specific, including Unix modules and optional WebSocket acceleration/proxy packages. They were not required for the working loopback read.

Run the included reader tests with:

```powershell
python -m unittest discover -s . -v
```

## Not independently verified

- All other G HUB versions and devices, League of Legends/Valorant-specific behavior.
- Persistent-profile selection and a physical device changing to/from onboard mode. The user configuration was not altered for those tests. Onboard warnings were tested with synthetic responses.
- Windows notification delivery under each user's notification settings, multiple monitors with negative coordinates, exclusive fullscreen games, resume from sleep and actual G HUB restart. Failure/recovery was tested with injected responses; actual agent restart was not forced.
- The indicator reports G HUB software state, not physical mouse settings or the correctness of G HUB's own switching behavior.

## Quick acceptance check

1. Launch G HUB and the indicator. Compare the profile labels.
2. Minimize G HUB, focus a configured game for a few seconds, and watch the indicator update. Return to an unmapped app and check the Desktop transition.
3. Optionally enable notifications from **⋯** and repeat. Windows may suppress notification balloons.
4. Drag the overlay, quit it and reopen it to confirm the saved position. Double-click the tray icon to hide/show it.
5. If desired, quit G HUB yourself: the indicator should show unavailable, then recover after G HUB restarts.
6. If you use persistent profiles or onboard mode, check those explicitly against G HUB. An onboard warning means the displayed software profile is not a claim about the physical device's slot.
