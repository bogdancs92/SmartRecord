<?php
declare(strict_types=1);

/*
 * The web page of the meeting list: the computers and what they are doing, the meetings, and a form to add, change
 * and delete meetings. It is one file, with no library and nothing loaded from elsewhere: the page talks to api.php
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

header('Content-Type: text/html; charset=utf-8');
header('Cache-Control: no-store');
header("Content-Security-Policy: default-src 'none'; connect-src 'self'; img-src data:; style-src 'nonce-$nonce'; "
    . "script-src 'nonce-$nonce'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'");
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

button, input, select { font: inherit; color: inherit; }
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
input, select { width: 100%; min-height: 2.5rem; padding: .375rem .625rem; border: 1px solid var(--field); border-radius: .375rem; background: var(--surface); }
input::placeholder { color: var(--muted); opacity: 1; }
input:focus-visible, select:focus-visible { outline-offset: 0; border-color: var(--ring); }
.buttons { display: flex; flex-wrap: wrap; gap: .5rem; }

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
        </section>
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

/** GET reads the list; POST replaces it (with the revision it was made on). Returns null when the list was changed in
 *  the meantime (412). */
async function call(method, list, etag) {
  const stamp = ++requests;
  const headers = {Accept: 'application/json', 'X-SmartRecord-Key': state.key};
  if (method === 'POST') Object.assign(headers, {'Content-Type': 'application/json', 'If-Match': etag});
  let res;
  try {
    res = await fetch(API, {
      method, headers, body: method === 'POST' ? JSON.stringify(list) : undefined,
      cache: 'no-store', credentials: 'omit', redirect: 'error',
      signal: AbortSignal.timeout ? AbortSignal.timeout(15000) : undefined,
    });
  } catch (err) {
    throw new Error(err.name === 'TimeoutError' ? 'The server did not answer in time.' : 'The server cannot be reached.');
  }
  let data = null;
  try { data = JSON.parse(await res.text()); } catch { /* not JSON: said below */ }
  if (res.ok) {
    if (!isObject(data)) throw new Error('The server did not answer with a meeting list.');
    return {list: normalise(data), etag: res.headers.get('ETag') || '', stamp};
  }
  if (res.status === 401) throw new Refused();
  if (res.status === 412) return null;
  const why = isObject(data) && typeof data.error === 'string' ? data.error : `the server answered ${res.status}`;
  const sentence = why.replace(/^[a-z](?=[a-z]* )/, letter => letter.toUpperCase()) + (/[.!?]$/.test(why) ? '' : '.');  // (not "Config.php")
  throw Object.assign(new Error(sentence), {status: res.status});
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
  else if (action === 'refresh') refresh();
  else if (action === 'sign-out') { $('key').value = ''; signOut(''); }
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
  if (state.list) { store.set(KEY, state.key); $('key').value = ''; }
});

document.addEventListener('visibilitychange', () => {
  if (!document.hidden && state.list && Date.now() - state.at > 5000) refresh();
});

if (state.key) view('app');
refresh();
})();
</script>
</body>
</html>
