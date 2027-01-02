GJALLARHORN - Heimdall's alerts on a trader's screen
====================================================

Nothing to install: Windows PowerShell and WPF are part of Windows.

Set it up on a trader's PC (once, as that trader, no admin rights):
double-click install-gjallarhorn.cmd in this folder. Or in one line:

    "\\server\share\Gjallarhorn\app\install-gjallarhorn.cmd" "\\server\share\Gjallarhorn"

Who gets which alerts is set in Bifrost, not here: Settings > Gjallarhorn >
Groups of traders puts Windows user names in groups, and each alert picks
the groups (or single traders) its pop-ups go to. A few minutes after
Gjallarhorn starts, this trader's user name shows up there, ready to be put
in groups. An alert for nobody in particular reaches every trader.

Gjallarhorn then starts at every logon. The other command files here:

    start-gjallarhorn.cmd       start it now (after it was stopped)
    stop-gjallarhorn.cmd        quit it now; it starts again at the next logon
    uninstall-gjallarhorn.cmd   quit it and stop it starting at logon
                                (install-gjallarhorn.cmd puts it back)

The folder the alerts are read from is in config.json, here, next to the app.
Heimdall writes it: change the folder in Bifrost (Settings > Gjallarhorn) and
every running Gjallarhorn follows within seconds, nothing to do on the PCs.
Traders see it, read-only, behind the gear at the bottom of the list.
This app folder can move too: change it in Bifrost, not in Explorer. Heimdall
copies the app there and every PC starts it from the new place. Keep the old
one until Bifrost says nobody starts Gjallarhorn from it any more.

What the trader gets:
  * one card at the bottom right, never a stack: it shows the most serious
    alert first, with "1 of 4" and arrows to step through the others.
    Acknowledge moves on to the next; Details opens the list; the cross hides
    the card (the alerts stay in the list). The card fades on its own after
    a while unless something in it is critical.
  * an icon by the clock with the number of alerts to acknowledge. Click it
    (or "Gjallarhorn" in the Start menu) for the list: go through the alerts
    with Previous / Next, see every row, copy the rows to Excel, acknowledge
    one or all, pause pop-ups for an hour.
  * closing the list only minimizes it. Gjallarhorn stops only with Quit, in
    the list or in the icon's menu (it asks first). Restart, in the same
    places, starts it again from the share, with any new version.
  * a horn call with each pop-up, more urgent with the severity (or the
    alert's own sound). At the bottom of the list, 'Alarm on / off' turns the
    sound off or on for this PC (pop-ups still come), and the slider beside it
    sets its volume: let go of it to hear the horn at that volume. 'Alarm
    sound' in the icon's menu is the same switch. Windows sounds chosen for an
    alert follow Windows' volume only. Both settings are kept on this PC.
  * zoom, as in a browser: Ctrl and the mouse wheel, Ctrl and + / - (Ctrl
    and 0 for 100%), or - 100% + at the bottom of the list. The list, its
    table and the card grow together; each trader's zoom is kept on their PC.

An acknowledgement is written to the share; Heimdall records who and when, and
the alert leaves every other trader's card too.

Each alert leaves every trader's list a set time after it fired, acknowledged
or not (Bifrost, Settings > Gjallarhorn, "Alerts stay for (hours)"; the list
shows when). Huginn then removes it from the share, and its acknowledgements
after it, never before.

Its log:    %LOCALAPPDATA%\Gjallarhorn\gjallarhorn.log (each start says which folder it reads)

This folder is published from Bifrost (Settings > Gjallarhorn). Publishing a
new version updates everyone at their next logon, or when they press Restart.
