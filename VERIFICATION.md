# Verification

## Version 1.0.7 checks

- All **167 automated tests passed**, including download/installer failure and retry, helper readiness before closing, fresh-runtime restarts, source migration, target/path/checksum validation, recovery and startup opt-out/migration.
- `python qa/verify_packaged_update.py` built isolated x64 one-file fixtures and completed both download → verify → install → new initialized overlay → successful startup acknowledgement flows. The old Windows fixture used the released v1.0.6 source; the new fixture used v1.0.7. The source fixture used a real Python process with the new source updater.
- The fixture substituted only release transport/device responses and startup registration access. Real ZIP/checksum/version validation, UI update handlers, native process handles, helper EXEs, atomic replacement, backups, separate extraction directories and restarted Windows UI initialization were exercised. These were disposable test copies, not an update of the user's installed app.
- Both restarted apps reported v1.0.7, a different process, the same saved center, preferences and custom port/database arguments, with no browser opening. The source interpreter and source files remained intact.
- A frozen helper also launched a disposable Python/Tk app through the source-recovery launcher. That app initialized Tk and continued after the helper exited, with bundle-specific Tcl/Tk paths removed. Unit checks verify restoration of the helper's DLL directory and preservation of unrelated environment settings on failed launches.
- A packaged baseline test reproduced successful replacement/restart with an older helper leaving its per-job status at `waiting` while its second result file recorded success. The new reader accepts either final record only when its token matches this exact job; new writers retry brief Windows sharing locks. Regressions also cover a permanent lock and exclusion of another job's result.
- The production v1.0.7 EXE's read-only diagnostic independently reported **Desktop: Default / 7700 DPI**. The user's installed v1.0.6 EXE was not replaced or restarted during validation.
- Runtime restart handling follows [PyInstaller's documented independent-process restart setting](https://pyinstaller.org/en/stable/common-issues-and-pitfalls.html#using-sys-executable-to-spawn-subprocesses-that-outlive-the-application-process-implementing-application-restart).
- The earlier v1.0.5 screenshot's source-mode classification was not reproduced in an ordinary frozen runtime. This release removes that manual-browser branch and supplies automatic installation for source runs as well; it does not claim that an unexplained runtime flag change was proved.

## Version 1.0.6 checks

- All **132 automated tests passed**, including six new regressions for the typed Shift response with no `enabled`, custom DPI edits without a profile change, Shift activation/release, invalid explicit flags, unknown responses and a mouse becoming available after startup.
- Reproduced the reported failure in the existing post-boot G HUB session: profile/card reads succeeded, but DPI Shift returned only the known state-type marker. Version 1.0.5 rejected it on every poll.
- Verified the installed G HUB UI's handling of the same response. The corrected live reader reported **3000 DPI**, cyan **#28FFDC**, from the active G502 X card while the profile remained **Desktop: Default**.
- A continuous GET-only check then captured **2300/orange → 500/white → 2300/orange → 7700/yellow → 8850/magenta → 7700/yellow**, with the profile unchanged. No DPI or G HUB settings were written by the reader.
- The packaged v1.0.6 Windows executable independently read **7700 DPI**, yellow **#FFFF14**, through its non-UI diagnostic mode. No installed overlay was replaced or restarted.
- Validation uses separate build/staging folders. The user's installed v1.0.5 executable is left unchanged so its in-app Update control can perform the upgrade.
- A new Windows reboot was not performed during these checks; the observed post-boot response and startup/late-device recovery fixtures cover this correction.

## Version 1.0.5 checks

- All **126 automated tests passed**, including larger caption rendering, information/update controls, release comparison, bounded downloads, digest mismatches, unsafe ZIPs, helper validation, backups and rollback.
- Native Windows integration fixtures with versioned x64 EXEs verified exact-process waiting, an atomic file swap, preserved launch arguments and restoration/relaunch after a failed new-version start. No user application was used as the swap target.
- A real public v1.0.3 ZIP and checksum download passed GitHub digests, ZIP/EXE SHA-256 and x64 PE checks. It was staged for validation only, not installed. Checking from v1.0.5 correctly offered no downgrade.
- Native visual inspection verified the larger closed label and information panel showing version, owner Mesosot, the GitHub link and a working manual check reporting up to date.

## Version 1.0.4 checks

- 86 automated tests passed as a full suite; one additional edited-custom-DPI-table regression passed with the other 17 DPI checks. Production source was unchanged after the full suite.
- The production GET-only reader and native glass overlay matched G HUB's visible G502 X sensitivity page: **7700 DPI**, yellow **#FFFF14**, with persistent mouse sensitivity locked.
- Verified the inactive `dpi_shift.activeDpi` and the device's default DPI differ from the active sensitivity shown by G HUB. Neither is used as a fallback.
- A real double-click on the live preview invoked the installed G HUB launcher and revealed its existing window. The G center remained fixed during expansion.
- A subsequent installed-EXE read picked up **6200 DPI**, cyan **#28FFDC**, while the profile remained **Desktop: Default**, following the earlier 7700/yellow observation. No G HUB settings or DPI writes were performed by the indicator.
- Custom value/table edits, same-profile updates, DPI Shift, unsupported/multiple/onboard mice, missing color metadata and read failure/recovery were also exercised with deterministic responses.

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
