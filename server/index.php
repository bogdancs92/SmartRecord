<?php
declare(strict_types=1);

/*
 * The web page of the meeting list: the computers and what they are doing, the meetings, and a form to add, change
 * and delete meetings; also the settings all the computers share (the YouTube client and the other settings, which a
 * computer takes with "Pull from server"), and files: the list or the settings can be saved as a JSON file, and
 * loaded from one. It is one file, with no library and nothing loaded from elsewhere: the page talks to api.php
 * (next to it) with the key that is typed once and kept in this browser until "Sign out".
 *
 * The page itself shows nothing private (the list only comes through api.php, which asks for the key). It sets a
 * strict Content-Security-Policy with a new nonce for each request: only the script and the style written below can
 * run, and the page can only talk to its own site.
 */

$nonce = base64_encode(random_bytes(16));
// api.php sits next to this file, wherever the folder is on the site ("/", "/smartrecord/", ...)
$api = rtrim(str_replace('\\', '/', dirname($_SERVER['SCRIPT_NAME'] ?? '/index.php')), '/') . '/api.php';
$api = json_encode($api, JSON_HEX_TAG | JSON_HEX_AMP | JSON_HEX_APOS | JSON_HEX_QUOT | JSON_UNESCAPED_SLASHES);

if (isset($_GET['manifest'])) {  // the app manifest: Add to Home screen (Android, iPhone) reads it from here
    header('Content-Type: application/manifest+json; charset=utf-8');
    header('Cache-Control: no-cache');
    echo json_encode(['name' => 'SmartRecord', 'short_name' => 'SmartRecord', 'start_url' => './', 'scope' => './',
        'display' => 'standalone', 'background_color' => '#f3f5f8', 'theme_color' => '#f3f5f8',
        'icons' => [['src' => './icon-192.png', 'sizes' => '192x192', 'type' => 'image/png'],
            ['src' => './icon-512.png', 'sizes' => '512x512', 'type' => 'image/png']]],
        JSON_UNESCAPED_SLASHES | JSON_PRETTY_PRINT);
    exit;
}
header('Content-Type: text/html; charset=utf-8');
header('Cache-Control: no-store');
header("Content-Security-Policy: default-src 'none'; connect-src 'self'; img-src 'self' data:; style-src 'nonce-$nonce'; "
    . "script-src 'nonce-$nonce'; manifest-src 'self'; worker-src 'self'; base-uri 'none'; form-action 'none'; "
    . "frame-ancestors 'none'");
header('X-Frame-Options: DENY');
header('X-Content-Type-Options: nosniff');
header('Referrer-Policy: no-referrer');
?>
<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="color-scheme" content="light dark">
<meta name="theme-color" content="#f3f5f8" media="(prefers-color-scheme: light)">
<meta name="theme-color" content="#12151a" media="(prefers-color-scheme: dark)">
<meta name="robots" content="noindex, nofollow">
<meta name="mobile-web-app-capable" content="yes">
<meta name="apple-mobile-web-app-capable" content="yes">
<meta name="apple-mobile-web-app-title" content="SmartRecord">
<link rel="manifest" href="?manifest">
<link rel="apple-touch-icon" href="icon-192.png">
<title>SmartRecord</title>
<link rel="icon" href="data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 16 16'%3E%3Ccircle cx='8' cy='8' r='6' fill='%23cf2f2f'/%3E%3C/svg%3E">
<style nonce="<?= $nonce ?>">
:root {
  color-scheme: light dark;
  --ground: #f3f5f8; --surface: #fff; --ink: #171b22; --muted: #556070;
  --line: #dde1e8; --field: #7d8797;
  --fill: #1a56b8; --on-fill: #fff; --link: #1a56b8; --ring: #1a56b8;
  --danger: #b42318; --danger-fill: #b42318; --danger-bg: #fdecea;
  --green: #1b7f46; --amber: #b85a0a; --red: #cf2f2f; --grey: #7f899a;
  --tint: color-mix(in srgb, var(--ink) 6%, transparent);
}
@media (prefers-color-scheme: dark) {
  :root {
    --ground: #12151a; --surface: #1a1e25; --ink: #e8ebf0; --muted: #9ba5b5;
    --line: #2b313b; --field: #6f7a8b;
    --fill: #2f6bd8; --link: #8ab4ff; --ring: #8ab4ff;
    --danger: #ff8a80; --danger-fill: #c4291c; --danger-bg: #3a1c1a;
    --green: #3ccf7a; --amber: #f0a23b; --red: #ff6b64; --grey: #8d97a8;
  }
}

* { box-sizing: border-box; }
html { font: 1rem/1.5 system-ui, -apple-system, "Segoe UI", Roboto, "Helvetica Neue", Arial, sans-serif; -webkit-text-size-adjust: 100%; }
body { margin: 0; min-height: 100dvh; background: var(--ground); color: var(--ink); accent-color: var(--fill); caret-color: var(--ring); }
::selection { background: color-mix(in srgb, var(--fill) 30%, transparent); }
[hidden] { display: none !important; }
:focus-visible { outline: 2px solid var(--ring); outline-offset: 2px; }
p { margin: 0; }
a { color: var(--link); text-underline-offset: .18em; }
code { font: .875em ui-monospace, "Cascadia Mono", Consolas, monospace; background: var(--tint); padding: .1em .35em; border-radius: .25rem; }
.muted { color: var(--muted); }

.wrap { max-width: 60rem; margin: 0 auto; padding: 1rem max(1rem, env(safe-area-inset-right)) 3rem max(1rem, env(safe-area-inset-left)); }
@media (min-width: 48rem) { .wrap { padding-block: 1.5rem 4rem; padding-inline: 1.5rem; } }

.bar { display: flex; flex-wrap: wrap; align-items: center; gap: .5rem 1rem; }
h1 { margin: 0 auto 0 0; font-size: 1.375rem; line-height: 1.2; font-weight: 650; }
.tools { display: flex; flex-wrap: wrap; align-items: center; gap: .5rem; }
h2 { margin: 0; font-size: 1.125rem; line-height: 1.3; font-weight: 600; text-wrap: balance; }
h3 { margin: 0; font-size: 1rem; font-weight: 600; }
section { margin-top: 2rem; }
section > h2 { margin-bottom: .75rem; }
.head { display: flex; flex-wrap: wrap; align-items: center; gap: .5rem 1rem; margin-bottom: .75rem; }
.head h2 { margin-right: auto; }
.said { font-size: .875rem; color: var(--muted); }

.panel { background: var(--surface); border: 1px solid var(--line); border-radius: .5rem; padding: 1rem; }
.narrow { display: grid; gap: .875rem; max-width: 26rem; margin: 0 auto; }
.notice { margin-top: 1rem; padding: .625rem .875rem; border: 1px solid var(--danger); border-radius: .375rem; background: var(--danger-bg); }
.error { color: var(--danger); font-weight: 500; }
.error:empty { display: none; }

.list { list-style: none; margin: 0; padding: 0; background: var(--surface); border: 1px solid var(--line); border-radius: .5rem; }
.row { padding: .75rem 1rem; }
.row + .row { border-top: 1px solid var(--line); }
.empty { color: var(--muted); }
.skeleton { display: block; width: 60%; height: 1rem; margin-block: .25rem; border-radius: .25rem; background: var(--line); animation: breathe 1.4s ease-in-out infinite; }
@keyframes breathe { 50% { opacity: .5; } }

.dot { width: .625rem; height: .625rem; margin-top: .4375rem; border-radius: 50%; background: var(--grey); }
.dot.received { background: var(--green); }
.dot.waiting { background: var(--amber); }
.dot.recording { background: var(--red); animation: live 1.8s ease-in-out infinite; }
@keyframes live { 50% { opacity: .35; } }
.computer, .who { display: grid; grid-template-columns: auto minmax(0, 1fr); column-gap: .625rem; }
.who > :last-child, .computer > :last-child { overflow-wrap: anywhere; }

.meeting { display: grid; grid-template-columns: minmax(0, 1fr); gap: .25rem 1.25rem; align-items: start; }
.title { overflow-wrap: anywhere; }
.link { display: block; overflow: hidden; font-size: .875rem; color: var(--muted); white-space: nowrap; text-overflow: ellipsis; }
.when { font-variant-numeric: tabular-nums; }
.sub { display: block; font-size: .875rem; color: var(--muted); }
.actions { display: flex; flex-wrap: wrap; align-items: center; gap: .25rem; margin-left: -.625rem; }
.confirm { display: flex; flex-wrap: wrap; align-items: center; justify-content: space-between; gap: .5rem 1rem; }
.confirm .actions { margin: 0; gap: .5rem; }
@media (min-width: 48rem) {
  .meeting { grid-template-columns: minmax(0, 1.8fr) minmax(9.5rem, 1fr) minmax(0, 1.8fr) 9.5rem; }
  .actions { justify-content: flex-end; margin-left: 0; margin-right: -.625rem; }
}

button, input, select, textarea { font: inherit; color: inherit; }
button { min-height: 2.5rem; padding: .375rem .875rem; border: 1px solid var(--field); border-radius: .375rem; background: var(--surface); cursor: pointer; transition: background-color .15s, border-color .15s; }
button:hover { background: color-mix(in srgb, var(--ink) 6%, var(--surface)); }
button:active { background: color-mix(in srgb, var(--ink) 12%, var(--surface)); }
button:disabled { opacity: .55; cursor: not-allowed; }
.primary { background: var(--fill); border-color: var(--fill); color: var(--on-fill); }
.primary:hover { background: color-mix(in srgb, var(--fill) 88%, black); }
.primary:active { background: color-mix(in srgb, var(--fill) 76%, black); }
.solid-danger { background: var(--danger-fill); border-color: var(--danger-fill); color: #fff; }
.solid-danger:hover { background: color-mix(in srgb, var(--danger-fill) 88%, black); }
.solid-danger:active { background: color-mix(in srgb, var(--danger-fill) 76%, black); }
.quiet { display: inline-flex; align-items: center; min-height: 2.25rem; padding: .25rem .625rem; border-color: transparent; background: none; color: var(--link); text-decoration: none; }
a.quiet { border: 1px solid transparent; border-radius: .375rem; cursor: pointer; transition: background-color .15s; }
.quiet:hover { background: var(--tint); text-decoration: underline; }
.quiet:active { background: color-mix(in srgb, var(--ink) 12%, transparent); }
.quiet.danger { color: var(--danger); }
@media (pointer: coarse) { button, .quiet { min-height: 2.75rem; } }

.form { display: grid; gap: .875rem 1rem; margin-bottom: 1rem; }
@media (min-width: 40rem) { .form { grid-template-columns: 1fr 1fr; } .wide { grid-column: 1 / -1; } }
label { display: grid; gap: .25rem; align-content: start; }
.label-text { font-size: .875rem; font-weight: 600; }
.label-text small { font-size: inherit; font-weight: 400; color: var(--muted); }
input, select, textarea { width: 100%; min-height: 2.5rem; padding: .375rem .625rem; border: 1px solid var(--field); border-radius: .375rem; background: var(--surface); }
textarea { min-height: 8rem; font: .875rem/1.5 ui-monospace, "Cascadia Mono", Consolas, monospace; resize: vertical; }
input::placeholder, textarea::placeholder { color: var(--muted); opacity: 1; }
input:focus-visible, select:focus-visible, textarea:focus-visible { outline-offset: 0; border-color: var(--ring); }
input:disabled, select:disabled, textarea:disabled { opacity: .55; cursor: not-allowed; }
.buttons { display: flex; flex-wrap: wrap; gap: .5rem; }
.hint { font-size: .875rem; color: var(--muted); }
.hint:empty { display: none; }
.channel { display: flex; flex-wrap: wrap; align-items: center; justify-content: space-between; gap: .25rem 1rem; }
.channel p { font-size: .875rem; }

details { margin-top: 1rem; }
summary { padding: .5rem 0; color: var(--muted); font-weight: 500; cursor: pointer; }
details[open] > summary { margin-bottom: .25rem; }

@media (prefers-reduced-motion: reduce) {
  .skeleton, .dot.recording { animation: none; }
  button, a.quiet { transition: none; }
}
</style>
</head>
<body>
<div class="wrap">
  <header class="bar">
    <h1>SmartRecord</h1>
    <div class="tools" id="tools" hidden>
      <span class="muted" id="updated"></span>
      <button type="button" data-action="refresh">Refresh</button>
      <button type="button" data-action="sign-out">Sign out</button>
    </div>
  </header>

  <main>
    <noscript><p class="notice">This page needs JavaScript.</p></noscript>

    <section id="login" hidden>
      <form class="panel narrow" id="login-form">
        <h2>Sign in</h2>
        <label>
          <span class="label-text">Server key</span>
          <input id="key" name="key" type="password" autocomplete="current-password" autocapitalize="off" spellcheck="false" required>
        </label>
        <p class="muted">The key from <code>config.php</code> on the server. It is the same one as in SmartRecord, under Settings.</p>
        <p class="error" id="login-note" role="alert"></p>
        <div class="buttons"><button class="primary" type="submit">Sign in</button></div>
      </form>
    </section>

    <section id="setup" hidden>
      <div class="panel narrow">
        <h2>The server is not set up yet</h2>
        <p id="setup-why"></p>
        <p class="muted">Copy <code>config.sample.php</code> to <code>config.php</code> next to <code>api.php</code>, put a key of at least 16 characters in it, then reload this page.</p>
      </div>
    </section>

    <div id="app" hidden>
      <p class="notice" id="notice" role="alert" hidden></p>
      <div id="content">
        <section aria-labelledby="h-computers">
          <h2 id="h-computers">Computers</h2>
          <ul class="list" id="computers"><li class="row"><span class="skeleton"></span></li></ul>
        </section>

        <section aria-labelledby="h-meetings">
          <div class="head">
            <h2 id="h-meetings">Meetings</h2>
            <span class="said" id="said" role="status"></span>
            <button type="button" class="primary" data-action="add" data-key="add:">Add meeting</button>
          </div>

          <form class="panel form" id="form" hidden>
            <h3 class="wide" id="form-title">Add meeting</h3>
            <label class="wide">
              <span class="label-text">Title <small>(optional)</small></span>
              <input name="title" type="text" autocomplete="off" maxlength="200">
            </label>
            <label class="wide">
              <span class="label-text">Meeting link</span>
              <input name="link" type="text" inputmode="url" autocomplete="off" autocapitalize="off" spellcheck="false" required>
            </label>
            <label>
              <span class="label-text">Starts</span>
              <input name="start" type="datetime-local" required>
            </label>
            <label>
              <span class="label-text">Repeat</span>
              <select name="repeat">
                <option value="once">Once</option>
                <option value="daily">Every day</option>
                <option value="weekdays">Mon-Fri</option>
                <option value="weekly">Every week</option>
                <option value="biweekly">Every 2 weeks</option>
              </select>
            </label>
            <label>
              <span class="label-text">Recorded by</span>
              <select name="computer"></select>
            </label>
            <label>
              <span class="label-text">Stop after silence <small>(minutes, optional)</small></span>
              <input name="silence" type="number" inputmode="decimal" min="0.5" max="180" step="any">
            </label>
            <p class="error wide" id="form-error" role="alert"></p>
            <div class="buttons wide">
              <button type="submit" class="primary" id="save">Add meeting</button>
              <button type="button" data-action="cancel">Cancel</button>
            </div>
          </form>

          <ul class="list" id="meetings"><li class="row"><span class="skeleton"></span></li><li class="row"><span class="skeleton"></span></li></ul>

          <details id="finished" hidden>
            <summary id="finished-title">Done</summary>
            <ul class="list" id="done"></ul>
          </details>

          <details id="list-file">
            <summary>Meeting list file</summary>
            <div class="panel form">
              <p class="hint wide">Save the list as a JSON file, or replace its meetings with those of a file saved before.</p>
              <div class="confirm wide" id="load-confirm" hidden>
                <p id="load-confirm-text"></p>
                <div class="actions">
                  <button type="button" class="solid-danger" data-action="list-load-yes" data-key="list-load-yes:">Replace the list</button>
                  <button type="button" data-action="list-load-no" data-key="list-load-no:">Keep the list</button>
                </div>
              </div>
              <p class="error wide" id="list-file-error" role="alert"></p>
              <div class="buttons wide">
                <button type="button" data-action="list-download" data-key="list-download:">Save file</button>
                <button type="button" data-action="list-load" data-key="list-load:">Load file…</button>
              </div>
            </div>
          </details>
        </section>

        <section aria-labelledby="h-phone">
          <h2 id="h-phone">Notifications on a phone</h2>
          <form class="panel form" id="phone-form" novalidate>
            <p class="hint wide">Install this page on the phone: on Android, the menu then <strong>Install app</strong> (or Add to Home screen); on an iPhone, Share then <strong>Add to Home Screen</strong>, and open SmartRecord from there. Then turn the notifications on, in that app.</p>
            <label class="wide">
              <span class="label-text">Tell me this many minutes before each meeting starts</span>
              <select id="phone-minutes">
                <option value="1">1 minute</option><option value="5">5 minutes</option><option value="10" selected>10 minutes</option>
                <option value="15">15 minutes</option><option value="30">30 minutes</option><option value="60">60 minutes</option>
              </select>
            </label>
            <p class="error wide" id="phone-error" role="alert"></p>
            <p class="hint wide" id="phone-note" role="status"></p>
            <div class="wide">
              <button type="button" class="primary" data-action="phone-on" data-key="phone-on:" id="phone-on">Turn notifications on</button>
              <button type="button" data-action="phone-test" data-key="phone-test:" id="phone-test" disabled>Send a test</button>
              <button type="button" class="quiet danger" data-action="phone-off" data-key="phone-off:" id="phone-off" disabled>Turn off</button>
            </div>
          </form>
        </section>

        <section aria-labelledby="h-settings">
          <h2 id="h-settings">Settings for all computers</h2>
          <form class="panel form" id="settings-form" novalidate>
            <p class="hint wide">Kept on this server, apart from the meeting list. On a PC, open SmartRecord, then Settings, then <strong>Pull from server…</strong> to take them. Whoever has the server key can read the YouTube secret and use the YouTube channel.</p>
            <label>
              <span class="label-text">YouTube client id</span>
              <input name="client_id" type="text" autocomplete="off" autocapitalize="off" spellcheck="false" disabled>
            </label>
            <label>
              <span class="label-text">YouTube client secret</span>
              <input name="client_secret" type="password" autocomplete="new-password" autocapitalize="off" spellcheck="false" disabled>
            </label>
            <div class="wide channel">
              <p id="token-line"></p>
              <button type="button" class="quiet danger" id="token-remove" data-action="token-remove" data-key="token-remove:" hidden disabled>Remove the channel</button>
            </div>
            <label class="wide">
              <span class="label-text">Other settings <small>(JSON, as in config.json)</small></span>
              <textarea name="json" rows="8" autocomplete="off" autocapitalize="off" spellcheck="false" placeholder='{ "max_hours": 6, "sound_threshold": 0.02 }' disabled></textarea>
            </label>
            <p class="error wide" id="settings-error" role="alert"></p>
            <p class="hint wide" id="settings-note" role="status"></p>
            <div class="buttons wide">
              <button type="submit" class="primary" id="settings-save" disabled>Save settings</button>
              <button type="button" data-action="settings-load" data-key="settings-load:" disabled>Load file…</button>
              <button type="button" data-action="settings-download" data-key="settings-download:" disabled>Save file</button>
            </div>
          </form>
        </section>

        <input type="file" id="file" accept=".json,application/json" hidden>
      </div>
    </div>
  </main>
</div>

<script nonce="<?= $nonce ?>">
(() => {
'use strict';

const API = <?= $api ?>;
const KEY = 'smartrecord-key';          // the key, kept in this browser until "Sign out"
const LAST_COMPUTER = 'smartrecord-computer';
const REFRESH_MS = 30000;
const STALE_SECONDS = 300;              // an activity line that was not renewed for this long is out of date
const TRIES = 8;                        // how often a change is tried again when another computer changed the list first
const DAY = 86400000;
const REPEATS = {once: 'Once', daily: 'Every day', weekdays: 'Mon-Fri', weekly: 'Every week', biweekly: 'Every 2 weeks'};
const DOING = {waiting: 'waiting for the start of', recording: 'recording', saving: 'saving the recording of'};
const DAYS = ['Sun', 'Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat'];
const MONTHS = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'];
const START = /^(\d{4})-(\d{2})-(\d{2})T(\d{2}):(\d{2})(?::(\d{2}))?$/;
const NOT_SHARED = ['meeting_file', 'meeting_server_key'];        // where a computer finds the list: each keeps its own (as in api.php)
const OWN_FOLDERS = ['recordings_dir', 'ffmpeg_path'];            // the folders of one computer: not taken from a file
const YOUTUBE = ['youtube_client_id', 'youtube_client_secret'];   // two boxes of the form, not part of its JSON text
const TOKEN = 'youtube_token';                                    // the channel connected on a PC (its youtube_token.json): not part of the JSON text either
const TOKEN_FIELDS = ['access_token', 'refresh_token', 'scope', 'channel_id', 'channel_title', 'expires_at'];
const MAX_FILE = 1048576;                                         // a settings or list file is far smaller than this

const $ = id => document.getElementById(id);
const pad = n => String(n).padStart(2, '0');
const isObject = value => value !== null && typeof value === 'object' && !Array.isArray(value);
const sameComputer = (a, b) => String(a).trim().toLowerCase() === String(b).trim().toLowerCase();
const redact = text => text.replace(/\b(pwd|tk|p|passcode)=[^&\s]+/g, '$1=***');  // as in the logs of SmartRecord
const store = {
  get: name => { try { return localStorage.getItem(name) || ''; } catch { return ''; } },
  set: (name, value) => { try { localStorage.setItem(name, value); } catch { /* private mode: not kept */ } },
  del: name => { try { localStorage.removeItem(name); } catch { /* nothing to remove */ } },
};

const state = {
  key: store.get(KEY),
  list: null, etag: '', at: null,       // the list as last read, its revision, and when
  stamp: 0,                             // the newest request whose answer was taken
  editing: '',                          // '' (no form), 'new', or the id of the meeting in the form
  confirming: '',                       // the id of the meeting that is asked "delete?"
  focus: '',                            // data-key of what takes the focus after the next render
  settings: null,                       // {etag} of the settings of the computers as last read (null until they were)
  token: null,                          // the YouTube channel in the settings form (a youtube_token.json), or null
  dirty: false,                         // the settings form has changes that are not saved
  loading: '',                          // what the file being chosen is for: 'settings' or 'list'
  incoming: null,                       // the meeting list of a file, until the user says whether it replaces the list
};
let requests = 0, inflight = null, refreshTimer = 0, saidTimer = 0;

// -- elements: text is always put in as text, never as HTML -------------------------------------------------------

function h(tag, attrs, ...kids) {
  const el = document.createElement(tag);
  for (const [name, value] of Object.entries(attrs || {})) {
    if (value !== false && value != null) el.setAttribute(name, value === true ? '' : String(value));
  }
  el.append(...kids.filter(kid => kid || kid === 0));
  return el;
}

function focusKey(key) {
  document.querySelector(`[data-key="${CSS.escape(key)}"]`)?.focus();
}

/** Puts new content in a container, unless it is the same as what is there: a list that did not change keeps the
 *  focus and the selection of whoever is using it, and one that did keeps the focus on the same control. */
function put(container, nodes) {
  const probe = document.createElement('div');
  probe.append(...nodes);
  if (probe.innerHTML === container.innerHTML) return;
  const active = container.contains(document.activeElement) ? document.activeElement.dataset.key : '';
  container.replaceChildren(...probe.childNodes);
  if (active) focusKey(active);
}

const button = (action, label, id = '', cls = 'quiet', extra = {}) =>
  h('button', {type: 'button', class: cls, 'data-action': action, 'data-id': id, 'data-key': `${action}:${id}`, ...extra}, label);

// -- times: a meeting's start is a local time of the computers; it is handled as a "wall clock" in UTC arithmetic, so
//    that daylight saving time never gets in the way (the same as the Windows program does) --------------------------

const wallOf = date => Date.UTC(date.getFullYear(), date.getMonth(), date.getDate(), date.getHours(), date.getMinutes(), date.getSeconds());

function wall(text) {
  const m = START.exec(text || '');
  return m ? Date.UTC(+m[1], m[2] - 1, +m[3], +m[4], +m[5], +(m[6] || 0)) : NaN;
}

/** When the meeting starts next (null for a one-off meeting that is over): the same rules as scheduler.next_start. */
function nextStart(meeting, now) {
  const start = wall(meeting.start);
  if (Number.isNaN(start)) return null;
  const repeat = meeting.repeat || 'once';
  if (repeat === 'weekdays') {
    let day = Math.max(start, now - now % DAY + start % DAY);
    if (day < now) day += DAY;
    while ([0, 6].includes(new Date(day).getUTCDay())) day += DAY;
    return day;
  }
  const days = {daily: 1, weekly: 7, biweekly: 14}[repeat];
  if (!days) return start >= now ? start : null;  // once
  const step = days * DAY;
  return start >= now ? start : start + step * Math.ceil((now - start) / step);
}

function whenText(ms, now) {
  const d = new Date(ms);
  const days = Math.floor(ms / DAY) - Math.floor(now / DAY);
  const year = d.getUTCFullYear() === new Date(now).getUTCFullYear() ? '' : ` ${d.getUTCFullYear()}`;
  const day = {0: 'Today', 1: 'Tomorrow', '-1': 'Yesterday'}[days] || `${DAYS[d.getUTCDay()]} ${d.getUTCDate()} ${MONTHS[d.getUTCMonth()]}${year}`;
  return `${day}, ${pad(d.getUTCHours())}:${pad(d.getUTCMinutes())}`;
}

const isoMinutes = ms => new Date(ms).toISOString().slice(0, 16);
const instant = text => { const d = new Date(text); return Number.isNaN(d.getTime()) ? null : d; };

function clock(when, now) {
  const time = `${pad(when.getHours())}:${pad(when.getMinutes())}`;
  return when.toDateString() === now.toDateString() ? time : `${DAYS[when.getDay()]} ${pad(when.getDate())} ${MONTHS[when.getMonth()]} ${time}`;
}

// -- what the Windows program shows, said the same way ------------------------------------------------------------

/** Whether the computer a meeting is assigned to has it: [kind, text], as scheduler.delivery. */
function delivery(meeting, now) {
  if (nextStart(meeting, now) === null) return ['done', 'Done'];
  const computer = meeting.computer || '';
  if (computer && sameComputer(meeting.received_by || '', computer)) return ['received', `${computer} has it`];
  if (!computer) return ['waiting', 'No computer chosen'];
  if (meeting.problem) return ['waiting', `${computer} could not schedule it: ${meeting.problem}`];
  return ['waiting', `Waiting for ${computer}`];
}

function activityOf(list, computer) {
  const found = Object.entries(list.activity).find(([name]) => sameComputer(name, computer));
  const line = found ? found[1] : null;
  return isObject(line) && ['state', 'title', 'since', 'seen'].every(name => name in line) ? line : null;
}

/** What a computer is doing: [kind, text], as activity.describe. */
function describe(line, now) {
  if (!line) return ['idle', 'not recording'];
  const since = instant(line.since), seen = instant(line.seen);
  const doing = `${DOING[line.state] || line.state} '${line.title}'`;
  if (!seen || (now - seen) / 1000 > STALE_SECONDS) {
    return ['stale', `no news${seen ? ` since ${clock(seen, now)}` : ''} (was ${doing})`];
  }
  return [line.state === 'waiting' ? 'waiting' : 'recording', `${doing}${since ? ` since ${clock(since, now)}` : ''}`];
}

function webUrl(text) {
  try {
    const url = new URL(text);
    return url.protocol === 'https:' || url.protocol === 'http:' ? url.href : '';
  } catch { return ''; }
}

// -- drawing the page ---------------------------------------------------------------------------------------------

function view(name) {
  for (const id of ['login', 'setup', 'app']) $(id).hidden = id !== name;
  $('tools').hidden = name !== 'app';
}

function notice(text) {
  $('notice').textContent = text;
  $('notice').hidden = !text;
}

function say(text) {
  $('said').textContent = text;
  clearTimeout(saidTimer);
  saidTimer = setTimeout(() => { $('said').textContent = ''; }, 4000);
}

function computerRow(list, name, now) {
  const [kind, text] = describe(activityOf(list, name), now);
  return h('li', {class: 'row computer'},
    h('span', {class: `dot ${kind}`, 'aria-hidden': 'true'}),
    h('p', {}, h('strong', {}, name), ' ', h('span', {class: 'muted'}, text)));
}

function meetingRow(meeting, shownAt, now, finished) {
  const id = meeting.id, title = meeting.title || 'Meeting';
  if (state.confirming === id) {
    return h('li', {class: 'row confirm', 'data-id': id},
      h('p', {}, finished ? `Delete “${title}” from the list?` : `Delete “${title}”? It will not be recorded any more.`),
      h('div', {class: 'actions'},
        button('delete-yes', 'Delete', id, 'solid-danger', {'aria-label': `Delete ${title}`}),
        button('delete-no', 'Keep', id, '')));
  }
  const [kind, text] = delivery(meeting, now);
  const link = redact(meeting.link || '');
  const video = webUrl(meeting.youtube_url || '');
  const repeat = meeting.repeat || 'once';
  return h('li', {class: 'row meeting', 'data-id': id},
    h('div', {},
      h('strong', {class: 'title'}, title),
      link && h('span', {class: 'link', title: link}, link)),
    h('div', {class: 'when'},
      h('time', {datetime: isoMinutes(shownAt)}, whenText(shownAt, now)),
      repeat !== 'once' && REPEATS[repeat] && h('span', {class: 'sub'}, REPEATS[repeat])),
    h('div', {class: 'who'},
      h('span', {class: `dot ${kind}`, 'aria-hidden': 'true'}),
      h('span', {}, text)),
    h('div', {class: 'actions'},
      video && h('a', {class: 'quiet', href: video, target: '_blank', rel: 'noopener noreferrer', 'aria-label': `Watch the recording of ${title}`}, 'Watch'),
      !finished && button('edit', 'Edit', id, 'quiet', {'aria-label': `Edit ${title}`}),
      button('delete', 'Delete', id, 'quiet danger', {'aria-label': `Delete ${title}`})));
}

function render() {
  const list = state.list;
  if (!list) return;
  const now = new Date(), wallNow = wallOf(now);

  const names = [...list.computers].sort((a, b) => a.localeCompare(b, 'en', {sensitivity: 'base'}));
  put($('computers'), names.length ? names.map(name => computerRow(list, name, now))
    : [h('li', {class: 'row empty'}, 'No computer uses this list yet. In SmartRecord on a PC, open Settings and enter the address of this site and the server key: the PC then shows up here.')]);

  const coming = [], over = [];
  for (const meeting of list.meetings) {
    const next = nextStart(meeting, wallNow);
    (next === null ? over : coming).push({meeting, next});
  }
  coming.sort((a, b) => a.next - b.next || String(a.meeting.title).localeCompare(String(b.meeting.title)));
  over.sort((a, b) => (wall(b.meeting.start) || 0) - (wall(a.meeting.start) || 0));
  put($('meetings'), coming.length ? coming.map(({meeting, next}) => meetingRow(meeting, next, wallNow, false))
    : [h('li', {class: 'row empty'}, over.length ? 'Nothing is scheduled.' : 'No meetings yet. Add one here, or from SmartRecord on a PC.')]);
  put($('done'), over.map(({meeting}) => meetingRow(meeting, wall(meeting.start), wallNow, true)));
  $('finished').hidden = !over.length;
  $('finished-title').textContent = `Done (${over.length})`;

  $('updated').textContent = state.at ? `Updated ${state.at.toTimeString().slice(0, 8)}` : '';
  if (state.focus) {
    focusKey(state.focus);
    state.focus = '';
  }
}

// -- the server ---------------------------------------------------------------------------------------------------

class Refused extends Error {}  // the server does not accept the key

function normalise(data) {
  return {
    ...data,
    computers: Array.isArray(data.computers) ? data.computers.map(String) : [],
    activity: isObject(data.activity) ? data.activity : {},
    meetings: Array.isArray(data.meetings) ? data.meetings.filter(isObject) : [],
  };
}

/** One request about a document the server keeps: the meeting list, or the settings of the computers ('settings').
 *  GET reads it; POST replaces it (with the revision it was made on). Returns {data, etag}, or null when the document was
 *  changed in the meantime (412). */
async function request(method, doc, content, etag) {
  const headers = {Accept: 'application/json', 'X-SmartRecord-Key': state.key};
  if (method === 'POST') Object.assign(headers, {'Content-Type': 'application/json', 'If-Match': etag});
  let res;
  try {
    res = await fetch(doc === 'settings' ? `${API}?doc=settings` : API, {
      method, headers, body: method === 'POST' ? JSON.stringify(content) : undefined,
      cache: 'no-store', credentials: 'omit', redirect: 'error',
      signal: AbortSignal.timeout ? AbortSignal.timeout(15000) : undefined,
    });
  } catch (err) {
    throw new Error(err.name === 'TimeoutError' ? 'The server did not answer in time.' : 'The server cannot be reached.');
  }
  let data = null;
  try { data = JSON.parse(await res.text()); } catch { /* not JSON: said below */ }
  if (res.ok) {
    if (!isObject(data)) throw new Error(`The server did not answer with ${doc === 'settings' ? 'settings' : 'a meeting list'}.`);
    if (doc === 'settings' && Array.isArray(data.meetings) && Array.isArray(data.computers)) {  // an older api.php answers with the list
      throw new Error('This server does not keep settings yet: upload the new api.php and index.php of the server folder.');
    }
    return {data, etag: res.headers.get('ETag') || ''};
  }
  if (res.status === 401) throw new Refused();
  if (res.status === 412) return null;
  const why = isObject(data) && typeof data.error === 'string' ? data.error : `the server answered ${res.status}`;
  const sentence = why.replace(/^[a-z](?=[a-z]* )/, letter => letter.toUpperCase()) + (/[.!?]$/.test(why) ? '' : '.');  // (not "Config.php")
  throw Object.assign(new Error(sentence), {status: res.status});
}

/** The meeting list: GET reads it; POST replaces it. Returns null when it was changed in the meantime. */
async function call(method, list, etag) {
  const stamp = ++requests;
  const got = await request(method, 'list', list, etag);
  return got && {list: normalise(got.data), etag: got.etag, stamp};
}

/** Takes what the server answered, unless an answer to a newer request was taken already. */
function take(got) {
  if (got.stamp < state.stamp) return;
  Object.assign(state, {list: got.list, etag: got.etag, stamp: got.stamp, at: new Date()});
  $('content').hidden = false;
  view('app');
  render();
}

/** Changes the list: reads the latest, applies `change` to it, and writes it back; when another computer changed the
 *  list in the meantime, it starts again from what that computer wrote, so nothing it did is lost. */
async function update(change) {
  let current = state.list ? {list: state.list, etag: state.etag} : null;
  for (let attempt = 0; attempt < TRIES; attempt++) {
    current = current || await call('GET');
    const next = JSON.parse(JSON.stringify(current.list));
    change(next);
    if (JSON.stringify(next) === JSON.stringify(current.list)) return;
    const saved = await call('POST', next, current.etag);
    if (saved) return take(saved);
    current = null;
    await new Promise(resolve => setTimeout(resolve, 50 + Math.random() * 250));
  }
  throw new Error('Other computers keep changing the list. Try again in a moment.');
}

/** Runs a task; what goes wrong is shown with `show`, except the key being refused and the server not being set up. */
async function guard(task, show) {
  try {
    await task();
    return true;
  } catch (err) {
    if (err instanceof Refused) signOut(state.key ? 'The server refused the key. Enter it again.' : '');
    else if (err.status === 503) { $('setup-why').textContent = err.message; view('setup'); }
    else show(err.message);
    return false;
  }
}

async function load() {
  await guard(async () => { take(await call('GET')); notice(''); }, message => {
    if (state.list) return notice(`${message} Showing the list from ${state.at.toTimeString().slice(0, 8)}.`);
    if (!store.get(KEY)) { $('login-note').textContent = message; return view('login'); }  // a key that is not kept yet: stay at the sign-in
    $('content').hidden = true;
    view('app');
    notice(message);
  });
  clearTimeout(refreshTimer);
  if (state.list) refreshTimer = setTimeout(() => { if (!document.hidden) refresh(); }, REFRESH_MS);
}

/** Reads the list again. Asking while it is being read does not read it twice. */
function refresh() {
  inflight = inflight || load().finally(() => { inflight = null; });
  return inflight;
}

function signOut(message) {
  store.del(KEY);
  Object.assign(state, {key: '', list: null, etag: '', at: null, editing: '', confirming: ''});
  clearTimeout(refreshTimer);
  $('form').hidden = true;
  forgetSettings();
  $('login-note').textContent = message || '';
  view('login');
  $('key').focus();
}

// -- changing the list --------------------------------------------------------------------------------------------

function newId(title) {
  const slug = title.normalize('NFKD').replace(/[^\x00-\x7f]/g, '').toLowerCase().replace(/[^a-z0-9]+/g, '-')
    .replace(/^-+|-+$/g, '').slice(0, 24).replace(/-+$/, '') || 'meeting';
  const random = Array.from(crypto.getRandomValues(new Uint8Array(3)), byte => pad(byte.toString(16))).join('');
  return `${slug}-${random}`;
}

const form = $('form');
const fields = form.elements;

function openForm(id) {
  const meeting = id === 'new' ? null : state.list.meetings.find(m => m.id === id);
  if (id !== 'new' && !meeting) return notice('That meeting is not in the list any more.');
  state.editing = id;
  $('form-title').textContent = meeting ? 'Edit meeting' : 'Add meeting';
  $('save').textContent = meeting ? 'Save changes' : 'Add meeting';
  $('form-error').textContent = '';
  fields.title.value = meeting ? meeting.title : '';
  fields.link.value = meeting ? meeting.link : '';
  const soon = new Date();
  soon.setHours(soon.getHours() + 1, 0, 0, 0);
  fields.start.value = meeting ? meeting.start.slice(0, 16) : `${soon.getFullYear()}-${pad(soon.getMonth() + 1)}-${pad(soon.getDate())}T${pad(soon.getHours())}:00`;
  fields.repeat.value = REPEATS[meeting && meeting.repeat] ? meeting.repeat : 'once';
  const names = [...state.list.computers].sort((a, b) => a.localeCompare(b, 'en', {sensitivity: 'base'}));
  if (meeting && meeting.computer && !names.some(name => sameComputer(name, meeting.computer))) names.push(meeting.computer);
  fields.computer.replaceChildren(h('option', {value: ''}, 'No computer yet'), ...names.map(name => h('option', {value: name}, name)));
  const preferred = meeting ? meeting.computer : (names.find(name => sameComputer(name, store.get(LAST_COMPUTER))) || (names.length === 1 ? names[0] : ''));
  fields.computer.value = names.find(name => sameComputer(name, preferred || '')) || '';
  fields.silence.value = meeting && meeting.split_after_silence_minutes != null ? meeting.split_after_silence_minutes : '';
  form.hidden = false;
  fields.title.focus({preventScroll: true});
  form.scrollIntoView({block: 'nearest'});
}

function closeForm(focus) {
  state.editing = '';
  form.hidden = true;
  focusKey(focus);
}

/** What the form says, or an Error saying what is wrong with it (the same rules as the Windows program). */
function readForm() {
  const title = fields.title.value.trim() || 'Meeting';
  const link = fields.link.value.trim();
  if (!link) throw new Error('The meeting link is empty.');
  const start = fields.start.value.slice(0, 16);
  if (!START.test(start)) throw new Error('Choose the date and time of the meeting.');
  const repeat = fields.repeat.value;
  const now = wallOf(new Date());
  if (repeat === 'once' && wall(start) <= now) throw new Error(`${whenText(wall(start), now)} is in the past.`);
  const typed = fields.silence.value.trim();
  const silence = typed === '' ? null : Number(typed.replace(',', '.'));
  if (silence !== null && !(silence >= 0.5 && silence <= 180)) {
    throw new Error(`Enter a number of minutes between 0.5 and 180 (not '${typed}').`);
  }
  return {title, link, start, repeat, silence, computer: fields.computer.value};
}

async function save(entry, editing) {
  const id = editing === 'new' ? newId(entry.title) : editing;
  await update(list => {
    const known = list.computers.find(name => sameComputer(name, entry.computer));
    if (entry.computer && !known && !list.meetings.some(m => m.id === id && sameComputer(m.computer || '', entry.computer))) {
      throw new Error(`${entry.computer} does not use this meeting list (any more).`);
    }
    const computer = known || entry.computer;
    const meeting = list.meetings.find(m => m.id === id);
    if (editing === 'new') {
      if (meeting) return;  // a try that already got through
      list.meetings.push({
        id, title: entry.title, link: entry.link, start: entry.start, repeat: entry.repeat,
        split_after_silence_minutes: entry.silence, computer, received_by: '', problem: '',
        youtube_url: '', youtube_video_id: '', youtube_channel: '', youtube_uploaded_at: '',
      });
      return;
    }
    if (!meeting) throw new Error('This meeting is not in the list any more (it was removed).');
    const planned = meeting.title !== entry.title || meeting.link !== entry.link || meeting.start.slice(0, 16) !== entry.start
      || (meeting.repeat || 'once') !== entry.repeat || (meeting.split_after_silence_minutes ?? null) !== entry.silence;
    const moved = !sameComputer(meeting.computer || '', computer);
    if (planned) {
      Object.assign(meeting, {title: entry.title, link: entry.link, repeat: entry.repeat, split_after_silence_minutes: entry.silence});
      if (meeting.start.slice(0, 16) !== entry.start) meeting.start = entry.start;
    }
    if (moved) meeting.computer = computer;
    // The computer that has to schedule it says so again when it does (until then the meeting is orange)
    if (planned || moved) Object.assign(meeting, {received_by: '', problem: ''});
  });
  return id;
}

async function remove(id) {
  state.confirming = '';
  notice('');
  const done = await guard(() => update(list => { list.meetings = list.meetings.filter(m => m.id !== id); }),
    message => notice(`The meeting was not deleted. ${message}`));
  if (done) say('Deleted');
  state.focus = done ? 'add:' : `delete:${id}`;
  render();
}

// -- the settings of the computers, and files ---------------------------------------------------------------------

/** The channel a youtube_token.json holds, as the program keeps it; null when a computer could not use it (without a
 *  refresh token it would stop working within the hour). The same rules as youtube.token_from. */
function tokenFrom(value) {
  if (!isObject(value) || typeof value.refresh_token !== 'string' || !value.refresh_token.trim()) return null;
  const token = {};
  for (const name of TOKEN_FIELDS) {
    if (!(name in value)) continue;
    if (typeof value[name] !== (name === 'expires_at' ? 'number' : 'string')) return null;
    token[name] = value[name];
  }
  return token;
}

const NO_REFRESH = 'This YouTube file has no refresh token, so a computer could not use it for more than an hour. On the PC, connect the channel again in SmartRecord (Settings), then load its youtube_token.json.';

/** What a file holds that can go in the settings: the config.json of a computer, the client file of Google Cloud
 *  (client_secret.json), or the youtube_token.json of a computer where a channel is connected. Throws an Error saying
 *  why it cannot. `settings` is null when the file holds no settings other than YouTube's. */
function readSettingsFile(data) {
  const none = {settings: null, id: '', secret: '', token: null, left: []};
  if (!isObject(data)) throw new Error('This file does not hold settings: it should be a JSON object.');
  if (Array.isArray(data.meetings) && Array.isArray(data.computers)) {
    throw new Error('This file is a meeting list, not settings. Load it under “Meeting list file”.');
  }
  const google = [data.installed, data.web].find(isObject);
  if (google) {
    if (typeof google.client_id !== 'string' || typeof google.client_secret !== 'string') {
      throw new Error('This looks like the client file of Google Cloud, but it has no client_id and client_secret.');
    }
    return {...none, id: google.client_id, secret: google.client_secret};
  }
  if (typeof data.refresh_token === 'string' || typeof data.access_token === 'string') {  // the file of a connected channel
    const token = tokenFrom(data);
    if (!token) throw new Error(NO_REFRESH);
    return {...none, token};
  }
  const settings = {}, left = [];
  for (const [name, value] of Object.entries(data)) {
    if (YOUTUBE.includes(name) || name === TOKEN) continue;
    if (NOT_SHARED.includes(name) || OWN_FOLDERS.includes(name)) left.push(name);
    else settings[name] = value;
  }
  const token = TOKEN in data ? tokenFrom(data[TOKEN]) : null;
  if (TOKEN in data && !token) throw new Error(NO_REFRESH);
  const text = name => typeof data[name] === 'string' ? data[name] : '';
  return {settings, id: text('youtube_client_id'), secret: text('youtube_client_secret'), token, left};
}

/** The document the server keeps, from what the form says: its JSON text, the two YouTube boxes and the channel (or
 *  null). Throws an Error saying what is wrong with it. */
function settingsDocument(text, id, secret, token) {
  let data = {};
  if (text.trim()) {
    try { data = JSON.parse(text); } catch (err) { throw new Error(`The settings are not valid JSON: ${err.message}.`); }
    if (!isObject(data)) throw new Error('The settings must be a JSON object: {"name": value, ...}.');
  }
  for (const name of Object.keys(data)) {
    if (NOT_SHARED.includes(name)) throw new Error(`“${name}” says where a computer finds the list: each computer keeps its own. Take it out.`);
    if (YOUTUBE.includes(name)) throw new Error(`Put “${name}” in its own box above, not in the JSON.`);
    if (name === TOKEN) throw new Error('The YouTube channel does not go in the JSON: load its youtube_token.json with “Load file…”.');
  }
  if (id.trim()) data.youtube_client_id = id.trim();
  if (secret.trim()) data.youtube_client_secret = secret.trim();
  if (token) data[TOKEN] = token;
  return data;
}

/** The parts of a document the form shows: the YouTube boxes, the channel (or null), and the JSON text of the other
 *  settings. */
function splitSettings(doc) {
  const {youtube_client_id: id, youtube_client_secret: secret, [TOKEN]: channel, ...rest} = doc;
  return {id: typeof id === 'string' ? id : '', secret: typeof secret === 'string' ? secret : '', token: tokenFrom(channel),
    text: Object.keys(rest).length ? JSON.stringify(rest, null, 2) : ''};
}

/** The meeting list a file holds. Throws an Error saying why a file is not one. */
function readListFile(data) {
  if (!isObject(data) || !Array.isArray(data.meetings)) {
    throw new Error('This file is not a meeting list. Settings are loaded under “Settings for all computers”.');
  }
  if (!data.meetings.every(m => isObject(m) && typeof m.id === 'string' && m.id)) {
    throw new Error('Some meetings of this file have no id: it is not a list that SmartRecord saved.');
  }
  return {computers: Array.isArray(data.computers) ? data.computers.map(String) : [], meetings: data.meetings};
}

const settingsForm = $('settings-form');
const inputs = settingsForm.elements;
const plural = (count, word) => `${count} ${word}${count === 1 ? '' : 's'}`;
const today = () => { const d = new Date(); return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}`; };

function showChannel() {
  const token = state.token;
  $('token-line').textContent = token
    ? `YouTube channel kept here: ${token.channel_title || token.channel_id || 'not named'}. A PC that pulls the settings is connected to it.`
    : 'No YouTube channel is kept here. Load a youtube_token.json to connect the other PCs to the same channel.';
  $('token-line').classList.toggle('muted', !token);
  $('token-remove').hidden = !token;
}

function fillSettings(doc) {
  const {id, secret, text, token} = splitSettings(doc);
  inputs.client_id.value = id;
  inputs.client_secret.value = secret;
  inputs.json.value = text;
  state.token = token;
  state.dirty = false;
  showChannel();
}

/** What is kept of the settings in this page (the secret and the channel included) is gone once the person signs out. */
function forgetSettings() {
  settingsForm.reset();
  for (const control of inputs) control.disabled = true;
  Object.assign(state, {settings: null, token: null, dirty: false, loading: '', incoming: null});
  showChannel();
  $('load-confirm').hidden = true;
  for (const id of ['settings-error', 'settings-note', 'list-file-error']) $(id).textContent = '';
}

/** Reads the settings of the computers into the form. A form with changes that are not saved is left as it is. */
async function loadSettings(explicit) {
  if (state.dirty) {
    if (explicit) $('settings-note').textContent = 'The settings were not read again: the form has changes that are not saved.';
    return;
  }
  await guard(async () => {
    const got = await request('GET', 'settings');
    state.settings = {etag: got.etag};
    fillSettings(got.data);
    for (const control of inputs) control.disabled = false;
    $('settings-error').textContent = '';
    $('settings-note').textContent = '';
  }, message => { $('settings-error').textContent = message; });
}

async function saveSettings(doc) {
  const got = await request('POST', 'settings', doc, state.settings.etag);
  if (!got) {  // changed in the meantime: what is on the server is shown, and nothing is lost without saying so
    state.dirty = false;
    await loadSettings(true);
    throw new Error('The settings were changed on the server in the meantime (in another browser?). They are shown again: check them and save again.');
  }
  state.settings = {etag: got.etag};
  fillSettings(got.data);
}

function download(name, data) {
  const url = URL.createObjectURL(new Blob([`${JSON.stringify(data, null, 2)}\n`], {type: 'application/json'}));
  const link = h('a', {href: url, download: name});
  document.body.append(link);
  link.click();
  link.remove();
  setTimeout(() => URL.revokeObjectURL(url), 30000);
}

function downloadSettings() {
  $('settings-error').textContent = '';
  try {
    download(`smartrecord-settings-${today()}.json`, settingsDocument(inputs.json.value, inputs.client_id.value, inputs.client_secret.value, state.token));
    $('settings-note').textContent = 'The file holds the YouTube secret and channel as they are: keep it private.';
  } catch (err) {
    $('settings-error').textContent = err.message;
  }
}

async function readJson(file) {
  if (file.size > MAX_FILE) throw new Error(`“${file.name}” is too big to be settings or a meeting list.`);
  try {
    return JSON.parse((await file.text()).replace(/^\uFEFF/, ''));
  } catch (err) {
    throw new Error(`“${file.name}” is not valid JSON: ${err.message}.`);
  }
}

/** Puts what a settings file holds in the form (nothing is kept on the server until Save settings). Returns what it
 *  took, in a sentence. */
function takeSettingsFile(name, found) {
  const took = [];
  if (found.settings) {
    inputs.json.value = Object.keys(found.settings).length ? JSON.stringify(found.settings, null, 2) : '';
    took.push(`Loaded ${plural(Object.keys(found.settings).length, 'setting')} from “${name}”.`);
  }
  if (found.id || found.secret) {
    if (found.id) inputs.client_id.value = found.id;
    if (found.secret) inputs.client_secret.value = found.secret;
    took.push(`Took the YouTube client from “${name}”.`);
  }
  if (found.token) {
    state.token = found.token;
    showChannel();
    took.push(`Took the YouTube channel from “${name}”.`);
  }
  if (found.left.length) took.push(`Left out, because they belong to one computer: ${found.left.join(', ')}.`);
  state.dirty = true;
  return took.join(' ') || `“${name}” holds no settings.`;
}

function offerList(name, found) {
  state.incoming = found;
  $('load-confirm-text').textContent = `Replace the ${plural(state.list.meetings.length, 'meeting')} of the list with the ${plural(found.meetings.length, 'meeting')} of “${name}”? `
    + 'This cannot be undone: choose Save file first to keep the list as it is.';
  $('load-confirm').hidden = false;
  focusKey('list-load-no:');
}

function dropIncoming() {
  state.incoming = null;
  $('load-confirm').hidden = true;
  focusKey('list-load:');
}

async function replaceList(control) {
  const found = state.incoming;
  if (!found) return;
  control.disabled = true;
  const done = await guard(() => update(list => {
    for (const name of found.computers) {
      if (!list.computers.some(known => sameComputer(known, name))) list.computers.push(name);
    }
    list.meetings = found.meetings;
  }), message => { $('list-file-error').textContent = message; });
  control.disabled = false;
  if (!done) return;
  dropIncoming();
  say('The list was replaced');
}

function chooseFile(kind) {
  state.loading = kind;
  $('file').multiple = kind === 'settings';  // the config, the client and the channel can be chosen together
  $('file').click();
}

$('file').addEventListener('change', async event => {
  const input = event.target, files = [...input.files], kind = state.loading;
  input.value = '';  // the same file can be chosen again
  state.loading = '';
  if (!files.length || !state.list) return;
  const problem = $(kind === 'settings' ? 'settings-error' : 'list-file-error');
  problem.textContent = '';
  if (kind === 'list') {
    try { offerList(files[0].name, readListFile(await readJson(files[0]))); } catch (err) { problem.textContent = err.message; }
    return;
  }
  const took = [], wrong = [];
  for (const file of files) {
    try { took.push(takeSettingsFile(file.name, readSettingsFile(await readJson(file)))); } catch (err) { wrong.push(err.message); }
  }
  if (took.length) $('settings-note').textContent = `${took.join(' ')} Check them, then choose Save settings.`;
  problem.textContent = wrong.join(' ');
});

settingsForm.addEventListener('input', () => {
  state.dirty = true;
  $('settings-note').textContent = '';
});

settingsForm.addEventListener('submit', async event => {
  event.preventDefault();
  const problem = $('settings-error'), submit = $('settings-save'), label = submit.textContent;
  problem.textContent = '';
  $('settings-note').textContent = '';
  let doc;
  try { doc = settingsDocument(inputs.json.value, inputs.client_id.value, inputs.client_secret.value, state.token); } catch (err) { problem.textContent = err.message; return; }
  submit.disabled = true;
  submit.textContent = 'Saving…';
  const saved = await guard(() => saveSettings(doc), message => { problem.textContent = message; });
  submit.disabled = false;
  submit.textContent = label;
  if (saved) $('settings-note').textContent = 'Saved.';
});

// -- notifications on a phone ------------------------------------------------------------------------------------
//
// The phone takes a subscription from the browser (Web Push) and gives it to api.php, which sends the notifications
// (api.php notify, every minute). The service worker (sw.js) shows them. Nothing is kept in the page but that the
// phone is on (the browser keeps the subscription itself).

/** Calls api.php?push=... with the key. GET when no body is given. */
async function pushRequest(action, body) {
  const headers = {Accept: 'application/json', 'X-SmartRecord-Key': state.key};
  if (body !== undefined) Object.assign(headers, {'Content-Type': 'application/json'});
  let res;
  try {
    res = await fetch(`${API}?push=${action}`, {
      method: body === undefined ? 'GET' : 'POST', headers,
      body: body === undefined ? undefined : JSON.stringify(body),
      cache: 'no-store', credentials: 'omit', redirect: 'error',
      signal: AbortSignal.timeout ? AbortSignal.timeout(15000) : undefined,
    });
  } catch { throw new Error('The server cannot be reached.'); }
  let data = null;
  try { data = JSON.parse(await res.text()); } catch { /* not JSON: said below */ }
  if (res.ok && isObject(data)) return data;
  if (res.status === 401) throw new Refused();
  throw new Error(isObject(data) && typeof data.error === 'string' ? data.error : `The server answered ${res.status}.`);
}

/** The public key of the server, as the browser wants it (bytes). */
const keyBytes = text => Uint8Array.from(atob(text.replace(/-/g, '+').replace(/_/g, '/')), c => c.charCodeAt(0));

/** The service worker of this folder, if the phone has it (null on a browser without notifications). */
async function phoneRegistration() {
  if (!('serviceWorker' in navigator) || !('PushManager' in window)) return null;
  return (await navigator.serviceWorker.getRegistration('./')) || null;
}

/** Shows whether notifications are on for this phone, and which buttons can be used. */
async function showPhone() {
  const note = $('phone-note');
  const reg = await phoneRegistration();
  const sub = reg ? await reg.pushManager.getSubscription() : null;
  const ios = /iPhone|iPad|iPod/.test(navigator.userAgent);
  const installed = matchMedia('(display-mode: standalone)').matches || navigator.standalone === true;
  let text = sub ? 'Notifications are on for this phone.' : 'Notifications are off for this phone.';
  if (ios && !installed) text += ' On an iPhone, they work only from the app on the Home Screen (see above).';
  note.textContent = text;
  $('phone-on').disabled = false;
  $('phone-test').disabled = !sub;
  $('phone-off').disabled = !sub;
}

async function turnPhoneOn() {
  const problem = $('phone-error');
  problem.textContent = '';
  $('phone-note').textContent = 'Asking the browser…';
  try {
    if (!('serviceWorker' in navigator) || !('PushManager' in window) || !('Notification' in window)) {
      throw new Error('This browser cannot send notifications. On an iPhone, add SmartRecord to the Home Screen and open it from there.');
    }
    if (await Notification.requestPermission() !== 'granted') {
      throw new Error('Notifications are not allowed for this page: allow them in the browser or phone settings, then try again.');
    }
    const reg = await navigator.serviceWorker.register('./sw.js');
    await navigator.serviceWorker.ready;
    const {key} = await pushRequest('key');
    const sub = (await reg.pushManager.getSubscription()) || await reg.pushManager.subscribe({userVisibleOnly: true, applicationServerKey: keyBytes(key)});
    await pushRequest('subscribe', {subscription: sub.toJSON(), minutes: Number($('phone-minutes').value)});
    await showPhone();
    $('phone-note').textContent = `Notifications are on: this phone is told ${$('phone-minutes').value} minutes before each meeting starts.`;
  } catch (err) {
    if (err instanceof Refused) return signOut('The key was refused: sign in again.');
    problem.textContent = err.message;
    await showPhone();
  }
}

async function testPhone() {
  const problem = $('phone-error');
  problem.textContent = '';
  try {
    const reg = await phoneRegistration();
    const sub = reg && await reg.pushManager.getSubscription();
    if (!sub) throw new Error('Turn the notifications on first.');
    await pushRequest('test', {subscription: sub.toJSON(), minutes: Number($('phone-minutes').value)});
    $('phone-note').textContent = 'The test was sent: it should appear on the phone within a minute.';
  } catch (err) {
    if (err instanceof Refused) return signOut('The key was refused: sign in again.');
    problem.textContent = err.message;
  }
}

async function turnPhoneOff() {
  const problem = $('phone-error');
  problem.textContent = '';
  try {
    const reg = await phoneRegistration();
    const sub = reg && await reg.pushManager.getSubscription();
    if (sub) {
      await pushRequest('unsubscribe', {endpoint: sub.endpoint});
      await sub.unsubscribe();
    }
    await showPhone();
    $('phone-note').textContent = 'Notifications are off for this phone.';
  } catch (err) {
    if (err instanceof Refused) return signOut('The key was refused: sign in again.');
    problem.textContent = err.message;
  }
}

// -- what the person does -----------------------------------------------------------------------------------------

document.addEventListener('click', event => {
  const control = event.target.closest('[data-action]');
  if (!control) return;
  const {action, id} = control.dataset;
  if (action === 'add') openForm('new');
  else if (action === 'edit') openForm(id);
  else if (action === 'cancel') closeForm(state.editing === 'new' ? 'add:' : `edit:${state.editing}`);
  else if (action === 'delete') { state.confirming = id; state.focus = `delete-no:${id}`; render(); }
  else if (action === 'delete-no') { state.confirming = ''; state.focus = `delete:${id}`; render(); }
  else if (action === 'delete-yes') remove(id);
  else if (action === 'refresh') refresh().then(() => { if (state.list) loadSettings(true); });
  else if (action === 'sign-out') { $('key').value = ''; signOut(''); }
  else if (action === 'settings-load') chooseFile('settings');
  else if (action === 'settings-download') downloadSettings();
  else if (action === 'token-remove') {
    state.token = null;
    state.dirty = true;
    $('settings-note').textContent = '';
    showChannel();
    focusKey('settings-load:');
  }
  else if (action === 'phone-on') turnPhoneOn();
  else if (action === 'phone-test') testPhone();
  else if (action === 'phone-off') turnPhoneOff();
  else if (action === 'list-load') chooseFile('list');
  else if (action === 'list-download') { if (state.list) download(`smartrecord-meetings-${today()}.json`, state.list); }
  else if (action === 'list-load-yes') replaceList(control);
  else if (action === 'list-load-no') dropIncoming();
});

form.addEventListener('keydown', event => {  // (Escape also closes the list of a choice: that is not for the form)
  if (event.key === 'Escape' && event.target.tagName !== 'SELECT') closeForm(state.editing === 'new' ? 'add:' : `edit:${state.editing}`);
});

form.addEventListener('submit', async event => {
  event.preventDefault();
  const problem = $('form-error'), submit = $('save'), label = submit.textContent, editing = state.editing;
  problem.textContent = '';
  let entry;
  try { entry = readForm(); } catch (err) { problem.textContent = err.message; return; }
  submit.disabled = true;
  submit.textContent = 'Saving…';
  let id = '';
  const saved = await guard(async () => { id = await save(entry, editing); }, message => { problem.textContent = message; });
  submit.disabled = false;
  submit.textContent = label;
  if (!saved) return;
  store.set(LAST_COMPUTER, entry.computer);
  say('Saved');
  closeForm(`edit:${id}`);
});

$('login-form').addEventListener('submit', async event => {
  event.preventDefault();
  await inflight;  // the look that found out the key was needed
  state.key = $('key').value.trim();
  $('login-note').textContent = '';
  await refresh();
  if (state.list) { store.set(KEY, state.key); $('key').value = ''; loadSettings(); }
});

document.addEventListener('visibilitychange', () => {
  if (!document.hidden && state.list && Date.now() - state.at > 5000) refresh();
});

showChannel();
if ('serviceWorker' in navigator) navigator.serviceWorker.register('./sw.js').catch(() => {});
if (state.key) view('app');
if (state.key) showPhone();
refresh().then(() => { if (state.list) loadSettings(); });
})();
</script>
</body>
</html>
