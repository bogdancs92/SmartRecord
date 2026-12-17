# SmartRecord meeting-list server

The meeting list of all your computers, kept on a web host instead of in a shared file, with a web page to see and
edit it from any browser (a phone too). The same server also keeps the **settings the computers have in common** (the
YouTube client, the YouTube channel, the recording options...), so that you can move them from one PC to another. It
is plain PHP and JavaScript: **no database, no extension, no Composer**. It was written for o2switch (cPanel), and runs
on any host with PHP 7.4 or later.

| File | What it is |
|---|---|
| `api.php` | What SmartRecord on Windows talks to: it reads and replaces the list, and the settings of the computers |
| `index.php` | The web page (the same address, without `api.php`): meetings, computers, settings, files to load and save |
| `config.sample.php` | Copy it to `config.php` and put your key in it |

`config.php` (your key) and `data\` (the list and the settings) are created on the host and are never in git.

## Put it on the host

1. In cPanel's **File Manager** (or with FTP / SFTP) make a folder in your web folder, for example
   `public_html/smartrecord`, and upload `api.php`, `index.php` and `config.sample.php` into it.
2. Copy `config.sample.php` to **`config.php`** and edit it: put your key between the quotes of `'key' => ''`. The
   key is a secret of at least 16 letters and digits (no quote, no backslash). To make one, in PowerShell:

   ```powershell
   $b = New-Object byte[] 16; [Security.Cryptography.RandomNumberGenerator]::Create().GetBytes($b); -join ($b | ForEach-Object { $_.ToString('x2') })
   ```

3. Use **HTTPS** (a host like o2switch offers a free certificate for your domain): SmartRecord sends the key with every
   request, and a plain `http://` address would send it in clear. Check that `https://yourdomain.com/smartrecord/` opens.
4. Open that address in a browser. The page asks for the key; with the right one it shows an empty list.

The list is saved in `data/meeting-list.php` (the previous version in `meeting-list.bak.php`), the settings of the
computers in `data/settings.php` (and `settings.bak.php`). The first line of these files makes PHP
print nothing and answer 404 when somebody asks for that file on the web, and the folder gets a `.htaccess` that
refuses all requests: the meeting links hold passcodes, and the settings hold a secret, so they stay private. Even
safer, keep `data/` **above** your web folder: in `config.php` remove the `//` in front of `'data_dir'` and put your folder there, for example
`/home/YOUR-CPANEL-USER/smartrecord-data`. A page that shows PHP code instead of the key request means PHP is not
running there: take the files down.

To update, upload the new `api.php` and `index.php` over the old ones. `config.php` and `data/` are not touched.

## Connect SmartRecord

On **each** computer, in SmartRecord's **Settings**, *File or server address*: `https://yourdomain.com/smartrecord` (the
folder, or the address of `api.php`), and the same **server key** next to the buttons. Then **Save**.

The first computer to be pointed at a new server copies its meeting list there; the next ones find it and use it as it
is. To go back to a file, choose a file in Settings again: if it does not exist yet, it starts as a copy of the list on
the server. Everything in the README works as with a file (dots, every computer looking each minute, what each computer
is doing now), and the computers need no shared drive any more, only the internet.

## The web page

- **Meetings** in the order they come, with the same dot as in the window (green: the computer that records it has
  scheduled it; orange: not yet; grey: over) and what the computers said about it. **Done** meetings are folded away, with
  the **Watch** link of their YouTube video.
- **Computers** that use the list, and what each one is doing now (red: recording, amber: waiting for the start of a
  meeting, grey: nothing, or no news for 5 minutes).
- **Add**, **Edit** and **Delete** a meeting. A changed meeting is scheduled again by its computer at its next look
  (within a minute, while SmartRecord is open on it).
- **Meeting list file**: *Save file* downloads the list as a JSON file (`smartrecord-meetings-DATE.json`); *Load file…*
  takes a list file (the `meeting-list.json` of a PC, for example) and, once you confirm, **replaces the meetings** of the
  list with those of the file. The computers of the file are added to the list, none is removed. It cannot be undone: save
  the list first if you want to keep it.
- **Settings for all computers**: see below.
- The page refreshes itself every 30 seconds while it is in view. A change is made on the latest version of the list: if a
  computer changed it a moment before, nothing is lost.
- The key is typed once and kept **in this browser** until you click **Sign out**: do not leave it signed in on a
  computer that is not yours. The page loads nothing from other sites.
- The times in the list are the local times of the computers (no time zone is stored). The page compares them with
  the clock of your browser, so use it in the time zone of the computers.

## Settings for all computers

To move a PC's settings and its YouTube connection to another PC, put them on the server, then take them from there:

1. On the web page, in **Settings for all computers**, click **Load file…** and choose, together or one by one:
   - the PC's **`config.json`** (in the SmartRecord folder; installed: `%LOCALAPPDATA%\SmartRecord`): its settings go
     in the *Other settings* box, and its YouTube client in the two boxes above it;
   - the **`client_secret.json`** you downloaded from Google Cloud: its client id and secret go in the two boxes;
   - the **`youtube_token.json`** of the PC where *Connect YouTube channel* was done: the channel is kept on the server
     (the page says which one), so the other PCs are connected to the same channel without asking Google again.

   Check what the page shows (it says what it loaded), edit the settings in the box if you want, then **Save settings**.
   Nothing is kept on the server before that. **Save file** downloads what is in the form as one JSON file
   (`smartrecord-settings-DATE.json`), which **Load file…** reads again.
2. On the other PC, in SmartRecord's **Settings**, enter the server address and key, then click **Pull from server…**
   (or run `SmartRecord pull`). SmartRecord first shows what would change (a secret is only shown as "(set)", a channel
   as its name); **OK** takes it into that PC's `config.json` (and `youtube_token.json`). Nothing is changed on a PC that
   does not ask.

What is **not** moved: where a PC finds the list (`meeting_file`, `meeting_server_key`: the server refuses them), and,
when a `config.json` is loaded in the page, the folders of one PC (`recordings_dir`, `ffmpeg_path`: the page leaves them
out and says so; type them in the box if you do want them everywhere). The pull also leaves out, and says so, a setting
this version of SmartRecord does not know, or whose value is not the kind it takes (a number where a text goes).

**Know what you keep there.** The settings are saved in clear in `data/settings.php`, and **whoever has the server key
can read the YouTube client secret and use the channel's token** (it allows uploading videos, and reading the channel).
Keep the key private, use HTTPS, and keep `data/` out of reach of the web (above). To forget the channel, click
*Remove the channel* and **Save settings**; to cut off a leaked token, remove SmartRecord's access in your Google
account (*Security*, then the third-party apps and services that have access to the account). The page forgets the
secret and the channel when you sign out.

## The API

`GET api.php` returns the list; `POST api.php` replaces the whole list. (POST, not PUT: some hosts refuse PUT.) Every
request carries the key in a header, `X-SmartRecord-Key: <key>` (or `Authorization: Bearer <key>`). The answer holds
the **revision** of the list in its `ETag` header. A change must name the revision it was made on, in `If-Match`:
if another computer changed the list in the meantime, nothing is written and the answer is 412: read the list again and
redo the change.

```
curl -i -H "X-SmartRecord-Key: YOUR-KEY" https://yourdomain.com/smartrecord/api.php
curl -i -X POST -H "X-SmartRecord-Key: YOUR-KEY" -H "If-Match: REVISION-FROM-THE-ETAG" --data-binary @list.json https://yourdomain.com/smartrecord/api.php
```

(In PowerShell, type `curl.exe`.) The list is a JSON object with `computers` (names), `meetings` (`id`, `title`,
`link`, `start` like `2026-12-08T14:00`, `repeat`, `computer`, ...) and `activity` (by computer). The server checks
that the meetings can be used before it saves them. Errors are `{"error": "..."}`:

| Code | Meaning |
|---|---|
| 200 | The list, or (after a POST) the list as saved; with its `ETag` |
| 400 | What was sent is not a meeting list, or not a settings object (the answer says what is wrong); or `doc` is neither `list` nor `settings` |
| 401 | The key is missing or wrong |
| 405 | Only GET and POST are used |
| 412 | `If-Match` is not the revision of the list any more: read it again and redo the change |
| 413 | More than 2 MB |
| 428 | `If-Match` is missing |
| 429 | This address sent too many wrong keys: it is refused for a while (see `Retry-After`, in seconds) |
| 500 | The saved list is damaged, or the host cannot read or write it: see the web site's error log |
| 503 | `config.php` is missing, or its key is shorter than 16 characters |

The settings of the computers are the second document of the same server: the same requests with **`?doc=settings`**
(`api.php?doc=settings`), the same key, `ETag` and `If-Match`, the same errors. They are one JSON object, like a
`config.json`, plus the channel under `youtube_token`; the server refuses an object that holds `meeting_file` or
`meeting_server_key`. A new server holds `{}`. A server older than this version ignores `?doc=` and answers with the
list: SmartRecord and the page notice it and say to upload the new `api.php`.

## Notifications on a phone

The page is an app: on Android, **Install app** (or Add to Home screen) in the browser menu; on an iPhone, **Share**, then
**Add to Home Screen**, then open SmartRecord from the Home Screen (iPhones take notifications only from there). Open the
app, sign in, then in **Notifications on a phone** choose how many minutes before the start, and **Turn notifications on**.
**Send a test** sends one message to this phone. This needs HTTPS (the address of the page starts with `https://`).

What it needs on the host:

- **A cron job, once a minute**, that runs the server (the command line only, never the web). In cPanel, *Cron Jobs*:
  `* * * * * /usr/local/bin/php /home/YOUR-CPANEL-USER/public_html/smartrecord/api.php notify`. Use the path of PHP that
  cPanel shows (it may be `/opt/cpanel/ea-php84/root/usr/bin/php`). Each line it prints is one message sent, or why one
  was not; cPanel can mail them to you, or send them to a file with `>> /home/.../notify.log 2>&1`.
- **The time zone** of the computers in `config.php`: `'timezone' => 'Europe/Paris'` (the default). The meeting times
  have no zone, so the server reads them in this one.
- The PHP `openssl` and `curl` extensions (standard on cPanel hosts).

What the phone is told: for each meeting whose next start is within the chosen minutes, one notification with the title
and the start time (and the computer). Each start is sent once. A phone that removed the notifications is forgotten.
The keys of the notifications are made by the server the first time (in `data/push.php`, behind the same first line as
the list): keep that file with the rest of `data/`.

## Somebody who tries keys

The key is the only lock on the list. A random one of 32 letters and digits cannot be found by trying, and the server
does not let anybody try: **10 different wrong keys from one address within 15 minutes, and that address is refused for
15 minutes** (answer 429), for everything, **the right key included** (a guesser would otherwise learn which guess was
right by being let in).

- The same wrong key again and again is not guessing, so it does not count: a computer whose key is wrong asks every
  minute, and must not block the other computers behind its address. A request without any key does not count either
  (the web page asks that way whether the server is set up).
- The address is the one the web host reports; an IPv6 address stands for its whole /64. Behind a proxy or a CDN
  (Cloudflare, for example) every visitor would have the proxy's address, and the limit would apply to all of them
  together.
- What is noted is in `data/wrong-keys.php`, behind the same first line as the list: the addresses and a short hash of
  each wrong key (never the key itself), forgotten after 15 minutes, 500 addresses at most. To let an address in at
  once, delete that file.
- The key is compared in constant time. It travels in a header, not in the address, so the host's access log does not
  hold it. It travels in clear over `http://`: use HTTPS.

## If it does not work

SmartRecord says what is wrong in the line above its list (*Problem with the meeting list*), with these words. The
web page tells the same in its own words.

- **The server refused the key**: the key in Settings is not the one in `config.php` (a space or a letter more or less?).
- **The server cannot be reached**: the address is wrong, the host is down, or the computer has no internet. Open the
  address in a browser.
- **The server did not answer with a meeting list**: the address is not the folder that holds `api.php`.
- **The server does not keep settings for the computers: it is older than this program**: upload the new `api.php` and
  `index.php` over the old ones (`config.php` and `data/` stay as they are).
- **The server answered 503**: `config.php` is missing or has no key. **500**: look at the error log of the web site in
  cPanel; the folder of the list (`data/`, or your `data_dir`) must be writable by the web site.
- **The server answered 429**: this address sent 10 different wrong keys within 15 minutes. Wait for the time it says,
  or delete `data/wrong-keys.php` on the server. A computer that keeps sending one wrong key is not the cause.
- **The web host refused the request (403)**: it is not the key (the server answers a wrong key with 401): the firewall of
  some shared hosts refuses requests it finds strange, for example a `POST` with a JSON body. Ask the host to allow
  them for `api.php`.

## What was tested

The program's unit tests (`tests\test_server.py`, run with the other tests) start PHP's own web server on a copy of
these files and test the API, the settings of the computers and the **pull** (with a temporary `config.json`, never
yours), and the web page's script with Node.js, against the rules of the program (when a meeting starts next, how what a
computer is doing reads, hiding the passcodes of a link, what a `config.json`, a Google client file and a
`youtube_token.json` give), and the limit on wrong keys (with the time given by the test, so that nothing waits for 15
minutes). The tests are skipped when PHP or Node.js is missing. The page was tried in a browser on a phone-sized and a
desktop-sized window, light and dark, also when the address is refused for too many wrong keys, and with files loaded in
its settings and list boxes (the download of a file was only checked up to the file it builds, not in a browser's own
download, and the file dialog was not opened). All of this ran with **PHP 8.4**. It is **not** yet tried on a real
o2switch account, with PHP 7.4 (the code avoids newer syntax on purpose), with LiteSpeed and the `.htaccess` it reads,
or by two computers at once over the internet. The **Pull from server...** button was tested with a stand-in for the
window (the real window was only built off-screen and measured), and the YouTube channel was never connected to a real
Google account for these tests.

Not built, to keep it small: an account per person, a limit across all addresses together (a crowd of addresses could
each try 10 keys per 15 minutes; against a random key of 32 characters that still cannot succeed), a history of changes
(only the last version of each document is kept, in `meeting-list.bak.php` and `settings.bak.php`).
