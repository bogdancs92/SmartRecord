# SmartRecord

Joins your online meetings at the scheduled time and records the **screen + sound while people
are talking**. Windows 10/11. No OBS or Streamlabs needed: it records with ffmpeg (installed
automatically) and the Windows sound system.

## How it works

1. **Windows Task Scheduler** starts SmartRecord 2 minutes before the meeting, even if SmartRecord
   is closed, and wakes the PC from sleep if needed.
2. It **opens the link**. Zoom links go straight into the Zoom desktop app (no browser prompt).
3. It **listens to Zoom's sound only**, not to other apps, through Windows' per-app volume meter.
   As soon as someone talks, it starts recording.
4. It records the **whole screen** and the **computer's sound** into an MP4 file in
   `Videos\SmartRecord`, named like `2026-12-08 14-00 Weekly sync.mp4`.
5. After **5 minutes of silence** (a break), it saves the file, cuts the silent end, and **stops**. It does
   not wait for sound again, and Zoom stays open. (The silence time is set per meeting with *Stop after*.)
6. Otherwise the session ends when the **Zoom meeting window closes** (meeting over), after **30 minutes of
   silence** (only if nothing was recorded yet), or after **8 hours**. SmartRecord then leaves the meeting by
   closing Zoom.

While a session runs, an **icon sits next to the clock** (bottom right of the screen): a red dot when
SmartRecord is recording, an amber ring while it waits for sound. Rest the mouse on it to read what it is
doing; **double-click** it to open the SmartRecord window, where *Stop recording* is.

## Install and set up (once per PC)

1. **Install SmartRecord.** Run **`SmartRecord-Setup-<version>.exe`**, the installer (about 40 MB; build it
   with `build.bat`, see [Building the installer](#building-the-installer)). Python and ffmpeg are included.
   - No administrator rights needed. It installs into `%LOCALAPPDATA%\Programs\SmartRecord` and adds a
     Start menu entry (and a desktop icon if you tick it).
   - It is not code-signed, so Windows may say "Windows protected your PC": click **More info**, then
     **Run anyway**. (Only a code-signing certificate removes that warning.)
   - Update: run a newer installer. Settings and meetings are kept.
   - Uninstall: Windows Settings > Apps. It also removes the meetings from the Windows Task Scheduler and
     asks whether to delete your settings and meeting list. Recordings are never deleted.
   - Where things are: settings, meeting list and logs in `%LOCALAPPDATA%\SmartRecord`; recordings in
     `Videos\SmartRecord`. `SmartRecord-cli.exe` (install folder) is the command-line version.
   - If the program is reinstalled or its folder is moved, the window registers the meetings with
     Windows again by itself the next time it opens.

   Working from the source code instead (development PC): double-click **`setup.bat`** (creates the Python
   environment, installs the dependencies and checks everything; already done on this PC), then use
   `SmartRecord.bat`. Everything below applies to both.
2. Install the **Zoom desktop app** (Zoom Workplace, https://zoom.us/download) and sign in.
   Without it, Zoom links open in the browser and need a click.
3. In **Zoom > Settings**, set these once. They are what makes joining fully automatic:
   - Audio: tick **"Automatically join audio by computer when joining a meeting"**. This one is
     essential: without it Zoom plays no sound, so nothing gets recorded.
   - Audio: tick "Always mute my microphone when joining a meeting".
   - Video: tick "Turn off my video when joining a meeting" and untick "Always show video
     preview dialog when joining a video meeting".
   - Optional, General: "Enter full screen automatically when starting or joining a meeting".
4. If you are not signed in to Zoom, put your name in `display_name` in `config.json`.
   Otherwise Zoom asks for a name and waits.
5. For unattended recordings:
   - Keep the PC on or asleep, not shut down. To let SmartRecord wake it: Power Options >
     advanced settings > Sleep > *Allow wake timers* = Enable.
   - Keep your Windows session open and the screen unlocked. A locked screen gives a
     sound-only recording (`.m4a`).

   SmartRecord keeps the PC awake while it records.

Click **Check setup** in the window (or run `SmartRecord doctor`) to verify everything.

## Use

Open **SmartRecord** from the Start menu (from the source code: double-click **`SmartRecord.bat`**):

- Paste the meeting **link**, give it a **title** (used for the file name), set the **date/time**
  and **repeat** (once, every day, Mon-Fri, every week, every 2 weeks), then click **Schedule**.
  You can close the window; the recording still happens.
- **Stop after N min without sound**: after this much silence the recording is saved (cut 15 seconds after
  the last sound) and SmartRecord stops listening: nothing more is recorded, and Zoom stays open. It starts at
  the general value (5, the `split_after_silence_minutes` setting) and applies to the recording or meeting you
  start or schedule with the form; the list shows it per meeting. Use a short value (1-2) for a video, and a
  value longer than the longest pause for a meeting. From 0.5 to 180 minutes.
- **Join & record now**: joins the pasted link immediately.
- **Record selected now**: runs a scheduled meeting immediately.
- **Stop recording**: saves the file and stops. You stay in the meeting.
- **Icon next to the clock**: shown during a session, whether Task Scheduler or you started it. A red dot
  means recording, an amber ring means waiting for sound (or saving the file). Hover for the details,
  double-click to open this window and press *Stop recording*. Windows may put a new icon behind the **^**
  arrow: drag it next to the clock once and it stays there. `"tray_icon": false` in `config.json` switches it off.
- **Recordings / Logs / Settings**: open the recordings folder, the log files, `config.json`.
- **Repair schedule**: re-creates the Windows tasks. Use it after moving the SmartRecord folder
  or changing `join_early_minutes`.

The same from a terminal opened in the SmartRecord folder (in PowerShell, type `.\SmartRecord`; with the
installed program, use `SmartRecord-cli.exe` in its folder instead of `SmartRecord`):

```bat
SmartRecord add "https://us02web.zoom.us/j/81234567890?pwd=..." --at "2026-12-08 14:00" --title "Weekly sync" --repeat weekly
SmartRecord list
SmartRecord remove weekly-sync-3f2a1b
SmartRecord add "https://zoom.us/j/..." --at "2026-12-08 14:00" --title "Long talk" --silence 10
SmartRecord record "https://zoom.us/j/..." --title "Ad-hoc call"
SmartRecord record "https://www.youtube.com/watch?v=..." --title "Video" --silence 1
SmartRecord record --app zoom.exe
SmartRecord stop
SmartRecord meter
SmartRecord doctor
```

`record <link>` joins and records now. `record --app zoom.exe` (no link) records the meeting you
are already in. `meter` shows the live sound level of each app. Dates also accept
`08/12/2026 14:00` (day first) or just `14:00` (today, or tomorrow if already past). Any setting
can be changed for one run with `--set key=value`. Put links in quotes: they contain `&`.

## Settings (`config.json`)

The **Settings** button opens the file (installed program: `%LOCALAPPDATA%\SmartRecord\config.json`).

| Setting | Default | Meaning |
|---|---|---|
| `recordings_dir` | `""` = `Videos\SmartRecord` | Where files are saved |
| `display_name` | `""` | Name shown in Zoom if you are not signed in |
| `join_early_minutes` | `2` | How early to join (click *Repair schedule* after changing) |
| `sound_threshold` | `0.01` | Level (0-1) that counts as talking; check with `SmartRecord meter` |
| `wait_for_sound_minutes` | `30` | Give up if nobody talks this long after joining |
| `split_after_silence_minutes` | `5` | Save the recording and end the session after this many minutes without sound. The window's **Stop after** field and `--silence` change it for one recording or meeting |
| `leave_after_silence_minutes` | `30` | End the session after this much silence (never less than the value above) |
| `keep_after_last_sound_seconds` | `15` | Seconds kept after the last sound when a file is cut |
| `max_hours` | `8` | Safety limit for one session |
| `tray_icon` | `true` | Show the icon next to the clock during a session (double-click opens the window) |
| `leave_meeting_when_done` | `true` | Close Zoom at the end (not when you press Stop) |
| `video_fps` | `15` | Frames per second of the screen recording |
| `video_codec_args` | x264 veryfast, CRF 28 | ffmpeg video options (lower CRF = better quality, bigger files) |
| `audio_bitrate` | `160k` | AAC sound quality |
| `ffmpeg_path` | `""` | Use another ffmpeg instead of the bundled one |
| `zoom_audio_apps` | `["zoom.exe"]` | Apps whose sound counts as the meeting |
| `zoom_meeting_window_class` | `ZPContentViewWndClass` | Window that exists while in a Zoom meeting |

## Good to know

- **Other platforms** (Teams, Google Meet, Webex...): the link opens in its app or the browser.
  You may have to click "Join" yourself. Recording then works the same way, using sound from
  any app.
- **Your microphone is not recorded**: only what the meeting plays. That's fine when you only
  listen.
- **Multiple screens**: all screens are recorded side by side.
- **Size and load**: about 47% of one CPU core for the video (measured on this PC). Files are
  small for static screens and larger with lots of movement, very roughly 100-400 MB per hour.
- Files shorter than 3 seconds of sound (a notification chime, say) are deleted automatically, and they do not end the session.
- **One meeting at a time**: when a scheduled meeting starts while another session is still
  running, the running one saves its file and stops. If another Zoom meeting is open, it is closed
  so the scheduled one can be joined.
- If a session crashed, unfinished pieces are kept in `Videos\SmartRecord\_temp`. The `.mkv`
  (video) and `.mka` (sound) files there play in VLC.
- Make sure you are allowed to record. In many countries participants must be informed.

## Troubleshooting

- **Nothing recorded**: look at the newest file in `logs\` (the **Logs** button). During a meeting, run
  `SmartRecord meter` to see which app makes sound and how loud. Adjust `sound_threshold` or
  `zoom_audio_apps` if needed. If Zoom's sound never shows up, SmartRecord switches to "any
  app" after 2 minutes.
- **Zoom asks for a name, passcode or "Join audio"**: see Setup steps 3 and 4. Passcodes must be in the
  link (`?pwd=...`).
- **Meeting not ending**: it ends after `leave_after_silence_minutes` anyway. Zoom's window
  detection may need a new `zoom_meeting_window_class` after a big Zoom update.
- **No icon next to the clock while recording**: Windows hides new icons behind the **^** arrow. Click the
  arrow and drag the SmartRecord icon next to the clock; Windows remembers it. Also check that `tray_icon` is
  `true` in `config.json`. If the icon is missing after Windows Explorer was restarted, it comes back within
  seconds.

## Building the installer

Run **`build.bat`** (after `setup.bat` has run once). It runs the unit tests, packs the program with
PyInstaller into `dist\SmartRecord\`, starts the result as a smoke test, and builds
`dist\SmartRecord-Setup-<version>.exe` with Inno Setup. Install Inno Setup once with
`winget install JRSoftware.InnoSetup`; without it you get a zip of the program instead (it runs from any
folder). The build takes about a minute.

- Change the version in `smartrecord\__init__.py` before building a new release.
- The recipes are `packaging\SmartRecord.spec` (PyInstaller: `SmartRecord.exe` window and
  `SmartRecord-cli.exe` console in one folder, ffmpeg bundled) and `packaging\SmartRecord.iss` (installer).
- The bundled ffmpeg is a GPL build. `packaging\THIRD-PARTY-NOTICES.txt` is installed next to the program:
  keep it with any copy you pass on, and check the license terms before distributing SmartRecord publicly.

## Files

```
SmartRecord.bat      start (window) / command line, from the source code
setup.bat            one-time setup of the source-code environment
build.bat            builds the installer: dist\SmartRecord-Setup-<version>.exe
config.json          settings          meetings.json   scheduled meetings
                     (source-code version; the installed program keeps them in %LOCALAPPDATA%\SmartRecord)
logs\                one log per session
smartrecord\         the program (Python): session.py (logic), recorder.py (ffmpeg),
                     winaudio.py (Windows sound), scheduler.py (Task Scheduler), tray.py (icon next
                     to the clock), gui.py, cli.py
packaging\           PyInstaller recipe, Inno Setup script, icon generator, notices (used by build.bat)
tests\               unit tests: .venv\Scripts\python -m unittest discover -s tests -t .
```
