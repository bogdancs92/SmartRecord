# SmartRecord meeting-list server

The meeting list of all your computers, kept on a web host instead of in a shared file, with a web page to see and
edit it from any browser (a phone too). It is plain PHP and JavaScript: **no database, no extension, no Composer**. It
was written for o2switch (cPanel), and runs on any host with PHP 7.4 or later.

| File | What it is |
|---|---|
| `api.php` | What SmartRecord on Windows talks to: it reads and replaces the list |
| `index.php` | The web page (the same address, without `api.php`): meetings, computers, add / edit / delete |
| `config.sample.php` | Copy it to `config.php` and put your key in it |

`config.php` (your key) and `data\` (the list) are created on the host and are never in git.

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

The list is saved in `data/meeting-list.php` (the previous version in `meeting-list.bak.php`). Its first line makes PHP
print nothing and answer 404 when somebody asks for that file on the web, and the folder gets a `.htaccess` that
refuses all requests: the meeting links hold passcodes, so they stay private. Even safer, keep the list **above** your
web folder: in `config.php` remove the `//` in front of `'data_dir'` and put your folder there, for example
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
- The page refreshes itself every 30 seconds while it is in view. A change is made on the latest version of the list: if a
  computer changed it a moment before, nothing is lost.
- The key is typed once and kept **in this browser** until you click **Sign out**: do not leave it signed in on a
  computer that is not yours. The page loads nothing from other sites.
- The times in the list are the local times of the computers (no time zone is stored). The page compares them with
  the clock of your browser, so use it in the time zone of the computers.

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
| 400 | What was sent is not a meeting list (the answer says what is wrong) |
| 401 | The key is missing or wrong |
| 405 | Only GET and POST are used |
| 412 | `If-Match` is not the revision of the list any more: read it again and redo the change |
| 413 | More than 2 MB |
| 428 | `If-Match` is missing |
| 429 | This address sent too many wrong keys: it is refused for a while (see `Retry-After`, in seconds) |
| 500 | The saved list is damaged, or the host cannot read or write it: see the web site's error log |
| 503 | `config.php` is missing, or its key is shorter than 16 characters |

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
- **The server answered 503**: `config.php` is missing or has no key. **500**: look at the error log of the web site in
  cPanel; the folder of the list (`data/`, or your `data_dir`) must be writable by the web site.
- **The server answered 429**: this address sent 10 different wrong keys within 15 minutes. Wait for the time it says,
  or delete `data/wrong-keys.php` on the server. A computer that keeps sending one wrong key is not the cause.
- **The web host refused the request (403)**: it is not the key (the server answers a wrong key with 401): the firewall of
  some shared hosts refuses requests it finds strange, for example a `POST` with a JSON body. Ask the host to allow
  them for `api.php`.

## What was tested

The program's unit tests (`tests\test_server.py`, run with the other tests) start PHP's own web server on a copy of
these files and test the API, and the web page's script with Node.js, against the rules of the program (when a meeting
starts next, how what a computer is doing reads, hiding the passcodes of a link), and the limit on wrong keys (with
the time given by the test, so that nothing waits for 15 minutes). The tests are skipped when PHP or Node.js is
missing. The page was tried in a browser on a phone-sized and a desktop-sized window, light and dark, also when the
address is refused for too many wrong keys. All of this ran with **PHP 8.4**. It is **not** yet tried on a real
o2switch account, with PHP 7.4 (the code avoids newer syntax on purpose), with LiteSpeed and the `.htaccess` it reads,
or by two computers at once over the internet.

Not built, to keep it small: an account per person, a limit across all addresses together (a crowd of addresses could
each try 10 keys per 15 minutes; against a random key of 32 characters that still cannot succeed), a history of changes
(only the last version is kept, in `meeting-list.bak.php`).
