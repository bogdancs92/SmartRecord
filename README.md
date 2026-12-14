# SmartRecord

Joins your online meetings at the scheduled time and records the **screen + sound while people
are talking**. Windows 10/11. No OBS or Streamlabs needed: it records with ffmpeg (installed
automatically) and the Windows sound system.

## How it works

1. **Windows Task Scheduler** starts SmartRecord 2 minutes before the meeting, even if SmartRecord
   is closed, and wakes the PC from sleep if needed.
2. It **opens the link**. Zoom links go straight into the Zoom desktop app (no browser prompt). Or, if you
   choose so in **Settings**, in a **full-screen browser** with no bars: Google Chrome as a new user who is not
   signed in, or SmartRecord's own browser (see [Open meetings in a full-screen browser](#open-meetings-in-a-full-screen-browser)).
3. It **listens to the meeting's sound only** (Zoom, or the browser window), not to other apps, through Windows'
   per-app volume meter. As soon as someone talks, it starts recording.
4. It records the **whole screen** and the **computer's sound** into an MP4 file in
   `Videos\SmartRecord`, named like `2026-12-08 14-00 Weekly sync.mp4`.
5. After **5 minutes of silence** (a break), it saves the file, cuts the silent end, and **stops**. It does
   not wait for sound again, and Zoom stays open. (The silence time is set per meeting with *Stop after*.)
6. Otherwise the session ends when the **Zoom meeting window closes** (meeting over), after **30 minutes of
   silence** (only if nothing was recorded yet), or after **8 hours**. SmartRecord then leaves the meeting by
   closing Zoom.

While a session runs, an **icon sits next to the clock** (bottom right of the screen): a red dot when
SmartRecord is recording, an amber ring while it waits for sound. Rest the mouse on it to read what it is
doing; **double-click** it to open the SmartRecord window, where *Stop recording* is. The icon of the SmartRecord
window itself (its title bar and its button in the taskbar) wears the same colours: **green** while nothing is
recorded, amber while a session waits for sound or saves the file, red while it records.

## Install and set up (once per PC)

1. **Install SmartRecord.** Run **`SmartRecord-Setup-<version>.exe`**, the installer (about 40 MB; build it
   with `build.bat`, see [Building the installer](#building-the-installer)). Python and ffmpeg are included.
   - No administrator rights needed. It installs into `%LOCALAPPDATA%\Programs\SmartRecord` and adds a
     Start menu entry (and a desktop icon if you tick it).
   - It is not code-signed, so Windows may say "Windows protected your PC": click **More info**, then
     **Run anyway**. (Only a code-signing certificate removes that warning.)
   - Update: run a newer installer. Settings and meetings are kept. When only the program changed, the small
     `SmartRecord-Update-<version>.exe` (`build_simple.bat`) is enough on a PC that already has SmartRecord.
   - Uninstall: Windows Settings > Apps. It also removes the meetings from the Windows Task Scheduler and
     asks whether to delete your settings, meeting list and logs. Recordings and a shared meeting list file are never deleted.
   - Where things are: settings, meeting list and logs in `%LOCALAPPDATA%\SmartRecord`; recordings in
     `Videos\SmartRecord`. `SmartRecord-cli.exe` (install folder) is the command-line version.
   - If the program is reinstalled or its folder is moved, the window registers the meetings with
     Windows again by itself the next time it opens.

   Working from the source code instead (development PC): double-click **`setup.bat`** (creates the Python
   environment, installs the dependencies and checks everything; already done on this PC), then use
   `SmartRecord.bat`. Everything below applies to both.
2. Install the **Zoom desktop app** (Zoom Workplace, https://zoom.us/download) and sign in.
   Without it, Zoom links open in the browser and need a click. If you would rather record meetings in a
   browser, skip this step and the Zoom settings below: choose **Google Chrome** or **SmartRecord's own browser**
   in **Settings** (see [Open meetings in a full-screen browser](#open-meetings-in-a-full-screen-browser)).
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
  and **repeat** (once, every day, Mon-Fri, every week, every 2 weeks), choose the computer that records it
  (**Recorded by**: this one, or another computer that uses the same meeting list), then click **Schedule**.
  You can close the window; the recording still happens. The dot in front of the meeting is **green** when the
  computer that records it has it, **orange** until then (see
  [Several computers](#several-computers-the-shared-meeting-list)).
- **Stop after N min without sound**: after this much silence the recording is saved (cut 15 seconds after
  the last sound) and SmartRecord stops listening: nothing more is recorded, and Zoom stays open. It starts at
  the general value (5, the `split_after_silence_minutes` setting) and applies to the recording or meeting you
  start or schedule with the form; the list shows it per meeting. Use a short value (1-2) for a video, and a
  value longer than the longest pause for a meeting. From 0.5 to 180 minutes.
- **Join & record now**: joins the pasted link immediately. The recording is added to the meeting list at once, as
  a meeting that is already over (**Done**), so that its recording can be uploaded from its line like any other.
  With the **Link** field empty it records the conference you are already in, in your own browser or app:
  SmartRecord opens nothing (whatever "Open meetings with" says in the settings), puts its window in the taskbar so
  that it does not hide the conference, and starts recording at the first sound from any app. The title defaults
  to "Recording". Nothing is added to the Windows Task Scheduler.
- **Record selected now (this PC)**: joins the selected meeting immediately, on this computer.
- **Stop recording**: saves the file and stops. You stay in the meeting (a browser window that SmartRecord
  opened closes, see [Open meetings in a full-screen browser](#open-meetings-in-a-full-screen-browser)).
- **Icon next to the clock**: shown during a session, whether Task Scheduler or you started it. A red dot
  means recording, an amber ring means waiting for sound (or saving the file). Hover for the details,
  double-click to open this window and press *Stop recording*. Windows may put a new icon behind the **^**
  arrow: drag it next to the clock once and it stays there. `"tray_icon": false` in `config.json` switches it off.
  This window's own icon (title bar, taskbar button) follows the session too, within two seconds: green when
  nothing is recorded, amber while a session waits for sound or saves, red while it records.
- **Recordings / Logs**: open the recordings folder and the log files.
- **Upload to YouTube**: when a meeting is **Done** and its recording file is there, its line in the list has an
  **Upload** cell. Click it to upload (a percentage shows while it runs), then **▶ Watch** opens the URL. The file
  and the line stay until you remove them. See
  [Upload recordings to YouTube](#upload-recordings-to-youtube).
- **Settings**: chooses the file that holds the meeting list (see below) and **how meetings open** (as before,
  in Google Chrome, or in SmartRecord's own browser); *Other settings* opens `config.json`; **Pull from server...**
  takes the settings and the YouTube channel that a server keeps for all the computers (it shows what would change,
  and asks first): see [Settings and YouTube for all computers](#settings-and-youtube-for-all-computers).
- **Selected meeting is recorded by ... Change**: gives the selected meeting to another computer. **Remove
  selected** deletes it from the list for every computer. **Refresh** looks at the list now (it is also looked at
  every minute).
- **Repair schedule**: re-creates the Windows tasks of the meetings scheduled on this PC. Use it after moving the
  SmartRecord folder or changing `join_early_minutes`.

The same from a terminal opened in the SmartRecord folder (in PowerShell, type `.\SmartRecord`; with the
installed program, use `SmartRecord-cli.exe` in its folder instead of `SmartRecord`):

```bat
SmartRecord add "https://us02web.zoom.us/j/81234567890?pwd=..." --at "2026-12-08 14:00" --title "Weekly sync" --repeat weekly
SmartRecord add "https://zoom.us/j/..." --at "2026-12-08 14:00" --title "Weekly sync" --computer OFFICE-PC
SmartRecord list
SmartRecord assign weekly-sync-3f2a1b OFFICE-PC
SmartRecord refresh
SmartRecord pull
SmartRecord remove weekly-sync-3f2a1b
SmartRecord add "https://zoom.us/j/..." --at "2026-12-08 14:00" --title "Long talk" --silence 10
SmartRecord record "https://zoom.us/j/..." --title "Ad-hoc call"
SmartRecord record "https://www.youtube.com/watch?v=..." --title "Video" --silence 1
SmartRecord record "https://zoom.us/j/..." --title "In Chrome" --set meeting_browser=chrome
SmartRecord browse "https://example.com"
SmartRecord record --app zoom.exe
SmartRecord stop
SmartRecord meter
SmartRecord doctor
```

`list` shows the meeting list, the computer that records each meeting, and whether it has it yet (`[green]` or
`[orange]`), then what each computer that is recording is doing; `assign` chooses another computer for a meeting; `refresh` does what the window does every minute
(schedules what is assigned to this computer); `remove` deletes a meeting for every computer. `record <link>` joins and records now. `record --app zoom.exe` (no link) records the meeting you
are already in. `browse <link>` opens a link in SmartRecord's own full-screen browser window, to see how it looks
(Alt+F4 closes it). `meter` shows the live sound level of each app. Dates also accept
`08/12/2026 14:00` (day first) or just `14:00` (today, or tomorrow if already past). Any setting
can be changed for one run with `--set key=value`. Put links in quotes: they contain `&`.

## Open meetings in a full-screen browser

**Settings > Open meetings with** (or `meeting_browser` in `config.json`) chooses how SmartRecord opens a meeting
link. It applies to every meeting on this PC.

| Choice | `meeting_browser` | What happens |
|---|---|---|
| **As before** (default) | `default` | Zoom and Teams links open in their desktop app, other links in your usual browser. |
| **Google Chrome, as a new user who is not signed in** | `chrome` | Chrome starts with a brand-new empty profile of its own (so: not signed in to anything, nothing saved), in *kiosk* mode: full screen with **no tabs, address bar or title bar**. Your own Chrome and its windows are not touched. |
| **SmartRecord's own browser** | `inapp` | A browser window inside SmartRecord (the Microsoft Edge engine, WebView2), not signed in, full screen with no bars. Nothing else to install on the PC (see the requirements below). |

In both browser choices:

- The recording shows **only the meeting page**: the window covers the whole screen, taskbar included, and is put on
  top when it opens. SmartRecord listens to that window's sound only (`chrome.exe`, or `msedgewebview2.exe`).
- A **Zoom link opens Zoom's web client directly** (`https://zoom.us/wc/join/<number>?pwd=...`), not the page that
  asks to open the Zoom app, so the Zoom desktop app is not needed. Your `display_name` is passed along. Other links
  (Meet, Teams, Webex...) open as they are.
- **Joining may still need a click** (your name, *Join*, a captcha, the meeting's own sound prompt): SmartRecord cannot
  press buttons in a web page for you. SmartRecord does not grant the page your camera or microphone either (it
  records what the meeting plays, not what you say).
- The window is **closed when the session ends**, whatever the reason (also after *Stop recording* and after the
  silence limit): a full-screen window has no buttons to leave the meeting with. Its data is deleted with it. If the
  window is closed by hand (**Alt+F4**) during a meeting, the session ends and the recording is saved.
- If the chosen browser **cannot be used** on the PC (Chrome not installed, WebView2 missing), SmartRecord says so in
  Settings, in *Check setup* and in the session's log, and opens the meeting the usual way instead, so a recording
  still happens.

Requirements: *Google Chrome* must be installed (any normal install). *SmartRecord's own browser* needs the
**Microsoft WebView2 runtime**, which comes with Windows 11 and with an up-to-date Windows 10 (it is installed with
Microsoft Edge); the installer and `setup.bat` include everything else. Both are tried out with a link of your choice:
`SmartRecord record "<link>" --silence 1 --set meeting_browser=chrome` (or `inapp`).

## Several computers: the shared meeting list

Everything is in **one list**, the meeting list: a file, or a small server of your own. Choose it in **Settings**: a
file (for example `\\NAS\Share\meeting-list.json`: the same file on each computer; it is created if it does not exist),
or the address of a [SmartRecord server](#the-list-on-a-web-server-instead-of-a-file) with its key (for example
`https://yourdomain.com/smartrecord`). It holds the **computers** that use it and the **meetings**. Without a shared
list, it stays on this PC.

- **You choose which computer records each meeting**: in the **Recorded by** box when you schedule it, or later with
  **Selected meeting is recorded by ... Change**.
- **Orange / green dot.** Orange: the chosen computer has not got the meeting yet. Green: it has scheduled it in the
  Windows Task Scheduler. Grey: the meeting is over. The **Status** column says which: *Waiting for PC-B*,
  *PC-B has it*, or why PC-B could not schedule it.
- **Every computer looks at the file every minute** (and when you click **Refresh**), while SmartRecord is open on
  it. It schedules the meetings assigned to it, drops the ones given to another computer or removed, and writes into
  the file what it did. The dots on the other computers then change at their next look: orange to green when a
  computer got a meeting, green to orange when you give a meeting to another one.
- **What each computer is doing right now.** The table **Computers using this list**, under the meetings, shows for
  each computer what its recording session is doing: a **red** dot and *recording 'Weekly sync' since 14:02*; an
  **amber** dot and *waiting for the start of 'Weekly sync' since 13:58* (the session has started, nobody has talked
  yet); *saving the recording of ...* at the end; a grey dot and *not recording* otherwise. It is written by the
  recording session itself, however that was started (a scheduled meeting, **Join & record now**, **Record selected
  now**, or **Join & record now** with an empty Link to record the conference you are already in), so it works with
  SmartRecord's window closed. The session puts it in the `activity` part of the file and takes it out when it ends.
  The other computers show it at their next look (within a minute, or at **Refresh**). The session never waits for
  the file: if it cannot be reached, the recording goes on and the line appears when it can.
- **A computer that stops without saying so** (switched off, crashed) is noticed: a session renews its line every
  minute, and a line that was not renewed for 5 minutes shows in grey as *no news since 14:35 (was recording
  'Weekly sync')*. It goes away when that computer records again, or when SmartRecord is opened on it.
- **A computer only answers while SmartRecord is open on it** (the window can stay minimized). A meeting scheduled
  earlier is recorded even when the window is closed, but a *new* assignment, or a change, waits for the window of
  that computer to look at the list. That is what an orange dot means.
- If the list cannot be reached (network down, another computer off, the server down), recordings still happen: each
  computer keeps its own copy of the meetings it scheduled. Nothing is changed on this PC while the list cannot be read.
- Changing the file or the server in **Settings** starts the new one as a copy of the current list, if it does not exist
  yet (a new server is empty). An existing list is used as it is.
- **Remove selected** deletes a meeting from the list; each computer drops its entry at its next look. If its recording
  was uploaded to YouTube, it also asks whether to delete the recording file on this computer (the video on YouTube is
  not touched).
- A meeting that is over stays in the list (grey) until you remove it. It is not recorded again.
- Changes are made one computer at a time (a small `.lock` file next to the list; a server refuses a change made on an
  older version of the list, and the computer redoes it on the latest one), always on the latest content of the list,
  so two computers never lose each other's changes. The list is plain JSON: you can read it, and remove a computer that
  no longer exists from its `computers` list by hand (on a server: in `data\meeting-list.php`, below its first line).

### The list on a web server instead of a file

The `server\` folder holds a small PHP program for an ordinary web host (written for o2switch; no database). Its
`api.php` is what SmartRecord talks to, and its `index.php` is a **web page at the same address**, to see and edit the
list from any browser, a phone too: the meetings with their dot, what each computer is doing, and add / edit / delete.
The computers then need no shared drive, only the internet. Upload the folder, copy `config.sample.php` to `config.php`
with a key of your own, and enter the address and the key in **Settings** on each computer. Everything described above
works the same. The key is the only lock: an address that sends 10 different wrong keys within 15 minutes is refused
for the next 15 minutes. The steps, the API and what was tested: [server\README.md](server/README.md).

### Settings and YouTube for all computers

The same server keeps the **settings the computers have in common**. In its web page, *Settings for all computers* takes
a PC's `config.json`, the `client_secret.json` of your Google Cloud client and the `youtube_token.json` of the connected
channel (or you type them in), and the page can also **load or save the meeting list as a JSON file**. To set up
another PC: enter the server address and key in its **Settings**, then click **Pull from server...** (or run
`SmartRecord pull`). It shows what would change (a secret only as "(set)", a channel by its name), and asks; nothing
changes on a PC that does not ask.

- Not moved: `meeting_file` and `meeting_server_key` (where this PC finds the list), and, when a `config.json` is loaded
  in the page, the folders of that PC (`recordings_dir`, `ffmpeg_path`). A setting that this version does not know, or
  whose value is not of the kind it takes, is left out and listed as *Not taken*.
- The channel is on the server only if you loaded a `youtube_token.json` there. **Whoever has the server key can read
  the YouTube client secret and use that channel** (upload, and read its name): keep the key private and use HTTPS.
  Details, and how to forget the channel: [server\README.md](server/README.md#settings-for-all-computers).

## Upload recordings to YouTube

A meeting that is **over** (the list says **Done**) and whose recording file is on this computer gets an
**Upload** cell in its line. Click it; after a confirmation (file, title, channel, privacy) the upload runs in the
background, the cell shows its percentage, and when it finishes the cell becomes **▶ Watch** (a click opens the
video). The full URL is also shown below the list and in a message. **Nothing is deleted or removed automatically**:
the recording file and the meeting line stay until you remove them yourself, so you can test the video first. The URL
is also written in the shared meeting list, so the other computers show it too (the file itself stays on the computer
that recorded it).

On startup SmartRecord also looks in the recordings folder (the **Recordings** button opens it) for `.mp4` and `.m4a`
files that no line in the list accounts for, and adds each as a **Done** line once. This makes recordings from before
the upload feature existed (or files copied there by hand) uploadable too. A recording of a recurring meeting gets
its own **Done** line, because a recurring meeting always has a next time and never shows an Upload cell itself. A
file is not added twice, and nothing is scheduled with Windows for it; remove the line when you no longer need it.

**Connect the channel once.** SmartRecord needs a Google OAuth client of its own; Google does not provide one for a
program. On the Google Cloud console (https://console.cloud.google.com):

1. Create a project (or use one), enable **YouTube Data API v3** in *APIs & Services > Library*.
2. In *APIs & Services > OAuth consent screen*, configure it (External is fine; add your Google account as a test
   user while the app is not published).
3. In *APIs & Services > Credentials*, create an **OAuth client ID** of type **Desktop app**.
4. Copy its **client id** and **client secret** into **Settings > Upload to YouTube**, or put the downloaded
   `client_secret.json` next to `config.json` (in `%LOCALAPPDATA%\SmartRecord` for the installed program).
5. Click **Connect YouTube channel...**. The browser asks which Google account to use; choose the account that owns
   the channel. SmartRecord then shows the channel name. Uploads go to that channel only.

The grant is `youtube.upload` (plus `youtube.readonly`, to show the channel name). The refresh token is kept in
`youtube_token.json` in the data folder; **Disconnect** forgets it. The Google account must have the channel; a
Brand Account works if you choose that account/channel during consent. Videos are **private** by default: only the
channel's own account sees them until you make them public on YouTube. Change *Uploaded videos are* to `unlisted`
(anyone with the URL) or `public` in Settings if you prefer. The upload is resumable and reads the file in chunks (a
network glitch is retried); it is never started automatically.

## Settings (`config.json`)

The **Settings** button of the window chooses the meeting list (a file, or a server with its key). Its *Other settings*
button opens the file (installed program: `%LOCALAPPDATA%\SmartRecord\config.json`). With the list on a server,
**Pull from server...** fills these settings (and the YouTube channel) from what the server keeps for all the computers:
[Settings and YouTube for all computers](#settings-and-youtube-for-all-computers).

| Setting | Default | Meaning |
|---|---|---|
| `meeting_file` | `""` = list kept on this PC (`meeting-list.json`) | The meeting list, which every computer can reach: a file, or the address of a SmartRecord server (`https://...`). Choose it with **Settings** in the window |
| `meeting_server_key` | `""` | The key of the server when `meeting_file` is an address: the one in the server's `config.php`. It is kept here as plain text, so anybody who can read `config.json` has it. Set it in **Settings** |
| `recordings_dir` | `""` = `Videos\SmartRecord` | Where files are saved |
| `display_name` | `""` | Name shown in Zoom if you are not signed in |
| `meeting_browser` | `default` | How meetings open: `default` (as Windows opens the link), `chrome` (Google Chrome, new empty profile, full screen) or `inapp` (SmartRecord's own browser, full screen). Choose it in **Settings**. See [Open meetings in a full-screen browser](#open-meetings-in-a-full-screen-browser) |
| `join_early_minutes` | `2` | How early to join (click *Repair schedule* after changing) |
| `sound_threshold` | `0.01` | Level (0-1) that counts as talking; check with `SmartRecord meter` |
| `wait_for_sound_minutes` | `30` | Give up if nobody talks this long after joining |
| `split_after_silence_minutes` | `5` | Save the recording and end the session after this many minutes without sound. The window's **Stop after** field and `--silence` change it for one recording or meeting |
| `leave_after_silence_minutes` | `30` | End the session after this much silence (never less than the value above) |
| `keep_after_last_sound_seconds` | `15` | Seconds kept after the last sound when a file is cut |
| `max_hours` | `8` | Safety limit for one session |
| `tray_icon` | `true` | Show the icon next to the clock during a session (double-click opens the window) |
| `leave_meeting_when_done` | `true` | Close Zoom at the end (not when you press Stop) |
| `when_done.json` (not in config.json) | `nothing` | What the computer does once a recording is saved: the choice of the SmartRecord window's box (`shut down`, `hibernate`, `sleep` or `nothing`). It is kept in this file in the data folder, and cleared once a recording has been saved with it |
| `video_fps` | `15` | Frames per second of the screen recording |
| `video_codec_args` | x264 veryfast, CRF 28 | ffmpeg video options (lower CRF = better quality, bigger files) |
| `audio_bitrate` | `160k` | AAC sound quality |
| `ffmpeg_path` | `""` | Use another ffmpeg instead of the bundled one |
| `zoom_audio_apps` | `["zoom.exe"]` | Apps whose sound counts as the meeting |
| `zoom_meeting_window_class` | `ZPContentViewWndClass` | Window that exists while in a Zoom meeting |
| `youtube_client_id` | `""` | Google OAuth client id (type **Desktop app**) used to connect the YouTube channel; can be left empty when `client_secret.json` is in the data folder. Set it in **Settings** |
| `youtube_client_secret` | `""` | The client's secret (not really secret for a desktop app). Set it in **Settings** |
| `youtube_privacy` | `private` | What an uploaded video is: `private` (default), `unlisted` (anyone with the URL) or `public`. Set it in **Settings** |
| `youtube_category_id` | `22` | YouTube category of the upload: 22 = People & Blogs, 28 = Science & Technology, ... |
| `youtube_token.json` (not in config.json) | — | The connected channel's OAuth token, kept in the data folder; **Disconnect** in Settings deletes it |
| `client_secret.json` (not in config.json) | — | Optional: the OAuth client downloaded from Google Cloud, instead of pasting its id and secret in Settings |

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
- **Upgrading from an earlier version**: meetings scheduled with the earlier version are not carried over. Add them
  again in the window. Their old Windows entries are left alone (SmartRecord only manages the entries it made
  itself): if one fires, the log says the meeting is not in the list and nothing is recorded. To clear them, run
  `SmartRecord unschedule` and then `SmartRecord sync`.
- Make sure you are allowed to record. In many countries participants must be informed.

## Troubleshooting

- **Nothing recorded**: look at the newest file in `logs\` (the **Logs** button). During a meeting, run
  `SmartRecord meter` to see which app makes sound and how loud. Adjust `sound_threshold` or
  `zoom_audio_apps` if needed. If Zoom's sound never shows up, SmartRecord switches to "any
  app" after 2 minutes.
- **Zoom asks for a name, passcode or "Join audio"**: see Setup steps 3 and 4. Passcodes must be in the
  link (`?pwd=...`).
- **The browser window does not open, or the meeting opens the usual way**: look at the newest log in `logs\`; it
  says which browser could not be used and why. Chrome must be installed; SmartRecord's own browser needs the
  WebView2 runtime. If its window opens and closes at once, `logs\browser.log` has the reason.
- **A full-screen browser window is in the way** (a session that was stopped by force can leave one): press
  **Alt+F4**. The next session closes a window of this kind that it finds left open.
- **Meeting not ending**: it ends after `leave_after_silence_minutes` anyway. Zoom's window
  detection may need a new `zoom_meeting_window_class` after a big Zoom update.
- **No icon next to the clock while recording**: Windows hides new icons behind the **^** arrow. Click the
  arrow and drag the SmartRecord icon next to the clock; Windows remembers it. Also check that `tray_icon` is
  `true` in `config.json`. If the icon is missing after Windows Explorer was restarted, it comes back within
  seconds.
- **"Problem with the meeting list"** (the line above the list): the file cannot be reached (network down, share
  not available), or it cannot be read (it was edited by hand and is no longer valid JSON: the message says so). With
  a server, the message says what it answered, for example *the server refused the key: check the server key in
  Settings* or *the server cannot be reached* ([server\README.md](server/README.md) lists them). Nothing is changed
  while the list cannot be read, and recordings still use this PC's copies. Fix the file or the connection, then
  click **Refresh**.
- **"Pull from server..." says the list is not on a server**: put the address of a SmartRecord server (`https://...`) and
  its key in **Settings** first. *The server does not keep settings for the computers: it is older than this program*:
  upload the new `api.php` and `index.php` of `server\` (`config.php` and `data\` stay). *This computer already has
  the settings of the server* (`SmartRecord pull`: *Nothing to change on this computer*) is not a problem: nothing
  is different.
- **A dot stays orange**: the computer chosen for that meeting has not looked at the list yet. SmartRecord must be
  open on it (it can be minimized). If the Status column names a problem (for example *Access is denied*), that is
  what Windows answered on that computer when it tried to schedule the meeting.
- **A computer shows "no news since ..." in the table of computers**: it was recording, and has said nothing for more
  than 5 minutes. It is off or asleep, it lost the network or the file, or its SmartRecord was killed. The clocks of
  the computers should agree within a few minutes (the usual Windows time sync does), or a line looks out of date too
  early.
- **Connect YouTube does nothing or says no OAuth client**: create the Google OAuth client as described in
  [Upload recordings to YouTube](#upload-recordings-to-youtube) and paste its id and secret in Settings (or put
  `client_secret.json` next to `config.json`). The browser must be able to open; if it does not, the error message
  contains the address you can open yourself.
- **The YouTube upload is refused with `quotaExceeded`**: the default YouTube Data API quota is 10,000 units a day
  and one upload costs 1,600, so about six uploads a day. Ask Google for a quota increase for the Google Cloud
  project, or upload on another day. `invalid_grant` means the authorization expired or was revoked: use
  **Disconnect** then **Connect** again.
- **A meeting is Done but its line has no Upload cell**: no recording file was found for it on this computer (it was
  recorded on another computer, moved, or deleted), or it is empty. **Recordings** opens the folder; the file must be
  `.mp4` (or `.m4a` for a sound-only recording) and named with the meeting title.

## Building the installer

Run **`build.bat`** (after `setup.bat` has run once). It runs the unit tests, packs the program with
PyInstaller into `dist\SmartRecord\`, starts the result as a smoke test, and builds
`dist\SmartRecord-Setup-<version>.exe` with Inno Setup. Install Inno Setup once with
`winget install JRSoftware.InnoSetup`; without it you get a zip of the program instead (it runs from any
folder). The build takes about a minute.

**Light update: `build_simple.bat`.** The program itself is only two exe files (about 6 MB each, its code is
packed inside them); the rest of the full setup (about 40 MB) is Python, the libraries and ffmpeg. When none of
those changed since the last full setup, run **`build_simple.bat`** instead of `build.bat`: same tests, build and
smoke test, but the installer it makes, `dist\SmartRecord-Update-<version>.exe`, holds only `SmartRecord.exe`,
`SmartRecord-cli.exe` and the window's icon file.

- Run it on a PC that already has SmartRecord installed with a full setup: it replaces those files in the same
  folder. Settings, meetings and the Task Scheduler entries stay. Without such an installation (or if the
  installed program was packed with another Python) it refuses and asks for the full setup first.
- Enough while there is no new library with DLLs or `.pyd` files (a pure-Python one is packed inside the exe
  files), no other Python or PyInstaller version, no new ffmpeg and no new data file in `packaging\SmartRecord.spec`.
  Otherwise build and install the full setup with `build.bat`.
- It registers nothing: the full setup's uninstaller keeps working, and Windows Settings > Apps keeps showing
  the version of the last full setup (the window's title has the real one).

- Change the version in `smartrecord\__init__.py` before building a new release.
- The recipes are `packaging\SmartRecord.spec` (PyInstaller: `SmartRecord.exe` window and
  `SmartRecord-cli.exe` console in one folder, ffmpeg bundled), `packaging\SmartRecord.iss` (installer) and
  `packaging\SmartRecord-update.iss` (the update installer).
- The bundled ffmpeg is a GPL build. `packaging\THIRD-PARTY-NOTICES.txt` is installed next to the program:
  keep it with any copy you pass on, and check the license terms before distributing SmartRecord publicly.

## Files

```
SmartRecord.bat      start (window) / command line, from the source code
setup.bat            one-time setup of the source-code environment
build.bat            builds the installer: dist\SmartRecord-Setup-<version>.exe
build_simple.bat     builds the small update installer (the exe files only): dist\SmartRecord-Update-<version>.exe
config.json          settings (the installed program keeps its files in %LOCALAPPDATA%\SmartRecord)
local.json           this PC's own copy of the meetings it scheduled (not in git: it holds passcodes)
recordings.json      which recording file belongs to a meeting (on this PC; used by the Upload button)
youtube_token.json   the connected YouTube channel's token (not in git: it grants uploads)
client_secret.json   optional Google OAuth client (not in git)
meeting-list.json    the meeting list when no shared list is set (not in git); with a shared file or a server, that is the list
logs\                one log per session
smartrecord\         the program (Python): session.py (logic), recorder.py (ffmpeg),
                     winaudio.py (Windows sound), scheduler.py (Task Scheduler, meeting list), activity.py (what a
                     session is doing, written into the meeting list), tray.py (icon next to the clock, and the
                     window's own icon: green, amber, red),
                     browser.py (full-screen browser windows), youtube.py (OAuth + resumable upload),
                     recordings.py (which file belongs to a meeting), gui.py, cli.py
browser\             temporary data of a browser window, deleted at the end of each session (not in git)
server\              the meeting list and the common settings on a web host (PHP, for o2switch): api.php (what SmartRecord
                     talks to), index.php (the web page), config.sample.php; it is uploaded to the host, not installed
                     (server\README.md)
packaging\           PyInstaller recipe, Inno Setup scripts (full and update), icon generator, notices (used by build.bat)
tests\               unit tests: .venv\Scripts\python -m unittest discover -s tests -t .
                     (the tests of server\ need PHP, those of its page also Node.js: without them they are skipped)
```
