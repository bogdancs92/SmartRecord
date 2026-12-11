<?php
/**
 * SmartRecord meeting-list server (PHP): the API of the list that all your computers share.
 *
 * SmartRecord on Windows and the web page (index.php) both use this file. It needs PHP 7.4 or later and nothing else:
 * no database, no extension. Setup: README.md.
 *
 *   GET  api.php   the whole list (JSON). Its revision is in the ETag header.
 *   POST api.php   replaces the whole list. The If-Match header must hold the revision the change was made on: when
 *                  another computer changed the list in the meantime, the answer is 412 and nothing is written. Read
 *                  the list again and redo the change.
 *
 * The same two requests with ?doc=settings read and replace the settings that all the computers share (a JSON object
 * like SmartRecord's config.json, with the YouTube client id and secret in it). A computer takes them when its owner
 * asks ("Pull from server" in the Settings of SmartRecord, or `SmartRecord pull`); the web page edits them. They are
 * kept apart from the list, which every computer reads each minute.
 *
 * Every request sends the key of config.php in the X-SmartRecord-Key header (or as "Authorization: Bearer <key>").
 * An address that sends 10 different wrong keys within 15 minutes is refused (429) for 15 minutes.
 * The list is kept in data/meeting-list.php: a first line makes PHP print nothing and answer 404 when somebody asks
 * for that file on the web, so the meeting links (they often hold passcodes) stay private even without .htaccess.
 */
declare(strict_types=1);

// The two documents the server keeps, each with the version before the last change beside it (a way back from a
// mistake): "list", the meeting list, and "settings", what the computers share of their settings (an object like
// SmartRecord's config.json, with the YouTube client in it).
const DOCS = [
    'list' => ['file' => 'meeting-list.php', 'backup' => 'meeting-list.bak.php', 'temp' => 'meeting-list.tmp.php',
        'name' => 'list', 'what' => 'a meeting list'],
    'settings' => ['file' => 'settings.php', 'backup' => 'settings.bak.php', 'temp' => 'settings.tmp.php',
        'name' => 'settings', 'what' => 'settings the computers can use'],
];
// The settings that say where a computer finds the list. They are never shared, so they are never kept here.
const NOT_SHARED = ['meeting_file', 'meeting_server_key'];
const GUARD = "<?php http_response_code(404); exit; ?>\n";
// The web sites whose pages may call this API (the bookmark that imports Invisalign sessions).
const CORS_ORIGINS = ['https://www.aligneu.com'];
const MAX_BODY = 2000000;  // a list is a few kilobytes: this only stops nonsense
const MIN_KEY_LENGTH = 16;
// What every SmartRecord window relies on in a meeting (see Meeting in smartrecord/config.py).
const REPEATS = ['once', 'daily', 'weekdays', 'weekly', 'biweekly'];
const REQUIRED_TEXT = ['title', 'link', 'start'];
const OPTIONAL_TEXT = ['computer', 'received_by', 'problem', 'youtube_url', 'youtube_video_id', 'youtube_channel',
    'youtube_uploaded_at'];
// Somebody who tries keys is stopped: MAX_WRONG_KEYS different wrong keys from one address within WRONG_KEY_WINDOW
// seconds, and that address is refused for BLOCK_SECONDS (see the section "wrong keys").
const WRONG_KEYS_FILE = 'wrong-keys.php';
const WRONG_KEYS_TEMP_FILE = 'wrong-keys.tmp.php';
const MAX_WRONG_KEYS = 10;
const WRONG_KEY_WINDOW = 900;
const BLOCK_SECONDS = 900;
const MAX_ADDRESSES = 500;  // the addresses that are remembered at most (the oldest are forgotten first)

/** config.php is missing or wrong. */
final class SetupError extends RuntimeException
{
}

/** The stored list cannot be used. */
final class DamagedList extends RuntimeException
{
}

/** What was sent is not a meeting list the computers can use. */
final class BadList extends RuntimeException
{
}

// -- the settings -------------------------------------------------------------------------------------------------

/** The key and the folder of the list, from config.php. Throws SetupError while it is not set up. */
function settings(): array
{
    $file = __DIR__ . '/config.php';
    if (!is_file($file)) {
        throw new SetupError('config.php is missing: copy config.sample.php to config.php and put your key in it');
    }
    ob_start();  // anything config.php prints by mistake (a blank line after its closing tag) must not reach the answer
    try {
        $config = include $file;
    } catch (Throwable $e) {
        throw new SetupError('config.php has an error: ' . $e->getMessage());
    } finally {
        ob_end_clean();
    }
    $key = is_array($config) ? ($config['key'] ?? '') : '';
    $key = is_string($key) ? trim($key) : '';  // what is sent is trimmed too: a space pasted in config.php must not matter
    if (strlen($key) < MIN_KEY_LENGTH) {
        throw new SetupError('the key in config.php is missing or too short: use at least ' . MIN_KEY_LENGTH
            . ' characters');
    }
    $dir = is_array($config) ? ($config['data_dir'] ?? '') : '';
    return ['key' => $key, 'data_dir' => rtrim(is_string($dir) && $dir !== '' ? $dir : __DIR__ . '/data', '/\\')];
}

// -- what a meeting list is ---------------------------------------------------------------------------------------

function empty_list(): stdClass
{
    $list = new stdClass();
    $list->computers = [];
    $list->activity = new stdClass();
    $list->meetings = [];
    return $list;
}

/** What a document holds while nothing was saved. */
function empty_doc(string $doc): stdClass
{
    return $doc === 'settings' ? new stdClass() : empty_list();
}

/** Throws BadList saying why $data is not a settings document: a JSON object, without the settings that say where a
 *  computer finds the list. What each setting may hold is for the computers to judge: a newer one may know more. */
function check_settings($data): void
{
    if (!($data instanceof stdClass)) {
        throw new BadList('the settings must be a JSON object');
    }
    foreach (array_keys(get_object_vars($data)) as $name) {
        if (in_array((string) $name, NOT_SHARED, true)) {
            throw new BadList("\"$name\" says where a computer finds the list: it is not shared");
        }
    }
}

/** Throws BadList saying why $data is not what the document $doc holds. */
function check_doc(string $doc, $data): void
{
    if ($doc === 'settings') {
        check_settings($data);
    } else {
        check_list($data);
    }
}

/** Throws BadList saying why $data is not a meeting list the computers can use. */
function check_list($data): void
{
    if (!($data instanceof stdClass)) {
        throw new BadList('the list must be a JSON object');
    }
    $computers = $data->computers ?? null;
    if (!is_array($computers)) {
        throw new BadList('"computers" must be a list of computer names');
    }
    foreach ($computers as $name) {
        if (!is_string($name) || trim($name) === '') {
            throw new BadList('"computers" must be a list of computer names');
        }
    }
    // "activity" is only shown: the windows leave out what they cannot understand, so it is not checked here
    $meetings = $data->meetings ?? null;
    if (!is_array($meetings)) {
        throw new BadList('"meetings" must be a list of objects');
    }
    $seen = [];
    foreach ($meetings as $meeting) {
        if (!($meeting instanceof stdClass)) {
            throw new BadList('"meetings" must be a list of objects');
        }
        $id = $meeting->id ?? null;
        if (!is_string($id) || trim($id) === '') {
            throw new BadList('every meeting needs an id');
        }
        if (isset($seen[$id])) {
            throw new BadList("two meetings have the id '$id'");
        }
        $seen[$id] = true;
        foreach (REQUIRED_TEXT as $name) {
            if (!isset($meeting->$name) || !is_string($meeting->$name)) {
                throw new BadList("meeting '$id': \"$name\" must be text");
            }
        }
        foreach (OPTIONAL_TEXT as $name) {
            if (property_exists($meeting, $name) && !is_string($meeting->$name)) {
                throw new BadList("meeting '$id': \"$name\" must be text");
            }
        }
        if (!valid_start($meeting->start)) {
            throw new BadList("meeting '$id': \"start\" must look like 2026-12-08T14:00");
        }
        if (property_exists($meeting, 'repeat') && !in_array($meeting->repeat, REPEATS, true)) {
            throw new BadList("meeting '$id': \"repeat\" must be one of " . implode(', ', REPEATS));
        }
        $silence = $meeting->split_after_silence_minutes ?? null;
        if ($silence !== null && !is_int($silence) && !is_float($silence)) {
            throw new BadList("meeting '$id': \"split_after_silence_minutes\" must be a number, or null");
        }
    }
}

/** A local date and time as the windows write it: 2026-12-08T14:00 (seconds are allowed). */
function valid_start(string $text): bool
{
    if (!preg_match('/^(\d{4})-(\d{2})-(\d{2})T(\d{2}):(\d{2})(?::(\d{2}))?$/', $text, $m)) {
        return false;
    }
    return checkdate((int) $m[2], (int) $m[3], (int) $m[1]) && (int) $m[4] < 24 && (int) $m[5] < 60
        && (!isset($m[6]) || (int) $m[6] < 60);
}

/** The list as it is stored and served: always written the same way, so that a list that did not change keeps its revision. */
function encode($data): string
{
    return json_encode($data, JSON_PRETTY_PRINT | JSON_UNESCAPED_UNICODE | JSON_UNESCAPED_SLASHES
        | JSON_PRESERVE_ZERO_FRACTION | JSON_THROW_ON_ERROR) . "\n";
}

/** The ETag of a list: a short hash of its content. */
function revision(string $body): string
{
    return '"' . substr(hash('sha256', $body), 0, 20) . '"';
}

// -- the stored list ----------------------------------------------------------------------------------------------

/** Makes sure the folder exists, and keeps the web out of it (in case the host serves files as they are). */
function prepare_folder(string $dir): void
{
    if (!is_dir($dir) && !@mkdir($dir, 0750, true) && !is_dir($dir)) {
        throw new RuntimeException("the folder of the list cannot be created: $dir");
    }
    $htaccess = $dir . '/.htaccess';
    if (!is_file($htaccess)) {
        @file_put_contents($htaccess, "<IfModule mod_authz_core.c>\nRequire all denied\n</IfModule>\n"
            . "<IfModule !mod_authz_core.c>\nDeny from all\n</IfModule>\n");
    }
}

/** Runs $work while holding the lock of the list: one at a time to change it, any number to read it. */
function with_lock(string $dir, bool $write, callable $work)
{
    if ($write) {
        prepare_folder($dir);
    } elseif (!is_dir($dir)) {
        return $work();  // nothing was ever saved: there is nothing to protect
    }
    $handle = @fopen($dir . '/.lock', 'c');
    if ($handle === false || !flock($handle, $write ? LOCK_EX : LOCK_SH)) {
        throw new RuntimeException('the list cannot be locked');
    }
    try {
        return $work();
    } finally {
        flock($handle, LOCK_UN);
        fclose($handle);
    }
}

/** The stored document, the meeting list unless $doc says "settings" (an empty one while nothing was saved). Call with
 *  the lock held. Throws DamagedList. */
function load_list(string $dir, string $doc = 'list'): stdClass
{
    $file = $dir . '/' . DOCS[$doc]['file'];
    if (!is_file($file)) {
        return empty_doc($doc);
    }
    $text = @file_get_contents($file);
    if ($text === false) {
        throw new DamagedList('the stored ' . DOCS[$doc]['name'] . ' cannot be read');
    }
    if (strncmp($text, GUARD, strlen(GUARD)) === 0) {
        $text = (string) substr($text, strlen(GUARD));
    }
    try {
        $data = json_decode($text, false, 512, JSON_THROW_ON_ERROR);
        check_doc($doc, $data);
    } catch (JsonException | BadList $e) {
        throw new DamagedList('the stored ' . DOCS[$doc]['name'] . ' cannot be used (' . $e->getMessage()
            . '): fix or delete data/' . DOCS[$doc]['file']);
    }
    return $data;
}

/** The document as served and its revision: [body, ETag]. */
function read_list(string $dir, string $doc = 'list'): array
{
    return with_lock($dir, false, function () use ($dir, $doc): array {
        $body = encode(load_list($dir, $doc));
        return [$body, revision($body)];
    });
}

/**
 * Saves $data if the stored document still has the revision $expected (the one the change was made on). Returns the
 * saved document and its revision, or null when somebody changed it in the meantime.
 */
function replace_list(string $dir, stdClass $data, string $expected, string $doc = 'list'): ?array
{
    return with_lock($dir, true, function () use ($dir, $data, $expected, $doc): ?array {
        $current = revision(encode(load_list($dir, $doc)));
        // the revision is looked for inside what was sent: a proxy may have weakened it (W/"...") or added to it
        if (!preg_match('/[0-9a-f]{20}/', $expected, $found) || $found[0] !== trim($current, '"')) {
            return null;
        }
        $body = encode($data);
        $file = $dir . '/' . DOCS[$doc]['file'];
        $temp = $dir . '/' . DOCS[$doc]['temp'];
        if (is_file($file)) {
            @copy($file, $dir . '/' . DOCS[$doc]['backup']);
        }
        if (file_put_contents($temp, GUARD . $body) === false || !rename($temp, $file)) {  // in one step: nobody reads half of it
            @unlink($temp);
            throw new RuntimeException('the ' . DOCS[$doc]['name'] . ' could not be saved');
        }
        return [$body, revision($body)];
    });
}

// -- wrong keys ---------------------------------------------------------------------------------------------------
//
// Wrong keys are counted for the address they come from. MAX_WRONG_KEYS *different* wrong keys within WRONG_KEY_WINDOW
// seconds, and that address is refused for BLOCK_SECONDS, for everything and the right key included (a guesser would
// otherwise learn which guess was right by being let in). The same wrong key again and again is not guessing, so it
// does not count: a computer whose key is wrong asks every minute, and must not block the others behind its address.
// A request without any key is no guess either (the web page asks that way whether the server is set up).
// The key is long and random: guessing it cannot succeed anyway. This stops whoever tries, and keeps the guesses
// from filling the host's log with answers. What is counted is in data/wrong-keys.php (behind the same first line as
// the list): [address => ['keys' => short hashes of the wrong keys, 'since' => when the first came, 'until' => when
// the block ends, 0 for none]].

/** Who the wrong keys are counted for. An IPv6 address stands for its /64 (one person has all of them), an IPv4
 *  address written as IPv6 for the IPv4 address. */
function client_id(): string
{
    $packed = @inet_pton((string) ($_SERVER['REMOTE_ADDR'] ?? ''));
    if ($packed === false) {
        return 'unknown';  // no address to tell them apart: they share one count
    }
    if (strlen($packed) === 16) {
        if (strncmp($packed, str_repeat("\0", 10) . "\xff\xff", 12) === 0) {
            return (string) inet_ntop(substr($packed, 12));
        }
        return bin2hex(substr($packed, 0, 8)) . '/64';
    }
    return (string) inet_ntop($packed);
}

/** What is on record, from the file (without the lock: the file is replaced in one step). */
function load_wrong_keys(string $dir): array
{
    $text = @file_get_contents($dir . '/' . WRONG_KEYS_FILE);
    if (!is_string($text) || strncmp($text, GUARD, strlen(GUARD)) !== 0) {
        return [];
    }
    $found = json_decode((string) substr($text, strlen(GUARD)), true);
    return is_array($found) ? $found : [];
}

/** How many seconds $address must still wait before it is answered again (0: it may ask). */
function seconds_to_wait(string $dir, string $address, int $now): int
{
    $entry = load_wrong_keys($dir)[$address] ?? null;
    return is_array($entry) ? max(0, (int) ($entry['until'] ?? 0) - $now) : 0;
}

/** Notes that $address sent the wrong key $key; the MAX_WRONG_KEYS-th different one within the window blocks it. This
 *  never fails the request: a folder that cannot be written only means that nothing is counted. */
function note_wrong_key(string $dir, string $address, string $key, int $now): void
{
    try {
        with_lock($dir, true, function () use ($dir, $address, $key, $now): void {
            $all = load_wrong_keys($dir);
            $entry = is_array($all[$address] ?? null) ? $all[$address] : [];
            $keys = is_array($entry['keys'] ?? null) ? $entry['keys'] : [];
            $since = (int) ($entry['since'] ?? 0);
            $until = (int) ($entry['until'] ?? 0);
            if ($until > $now) {
                return;  // blocked already: a request that was on its way when the block began
            }
            if ($until > 0 || $now - $since > WRONG_KEY_WINDOW || $keys === []) {
                [$keys, $since] = [[], $now];  // a block that ended, or an old mistake: count again from now
            }
            $short = substr(hash('sha256', $key), 0, 12);
            if (!in_array($short, $keys, true)) {
                $keys[] = $short;
            }
            $all[$address] = ['keys' => $keys, 'since' => $since,
                'until' => count($keys) >= MAX_WRONG_KEYS ? $now + BLOCK_SECONDS : 0];
            save_wrong_keys($dir, $all, $now);
        });
    } catch (Throwable $e) {
        error_log('SmartRecord api.php: a wrong key was not counted: ' . $e->getMessage());
    }
}

/** Writes what is on record in one step, without what is over, and without the oldest when there are too many. */
function save_wrong_keys(string $dir, array $all, int $now): void
{
    foreach ($all as $address => $entry) {
        $over = !is_array($entry) || ((int) ($entry['until'] ?? 0) <= $now
            && $now - (int) ($entry['since'] ?? 0) > WRONG_KEY_WINDOW);
        if ($over) {
            unset($all[$address]);
        }
    }
    if (count($all) > MAX_ADDRESSES) {
        uasort($all, function (array $a, array $b): int {
            return (int) ($a['since'] ?? 0) <=> (int) ($b['since'] ?? 0);
        });
        $all = array_slice($all, -MAX_ADDRESSES, null, true);
    }
    $file = $dir . '/' . WRONG_KEYS_FILE;
    $temp = $dir . '/' . WRONG_KEYS_TEMP_FILE;
    if ($all === []) {
        @unlink($file);
        return;
    }
    if (file_put_contents($temp, GUARD . json_encode($all, JSON_THROW_ON_ERROR)) === false || !rename($temp, $file)) {
        @unlink($temp);
        throw new RuntimeException('the wrong keys could not be written');
    }
}

// -- the request --------------------------------------------------------------------------------------------------

function reply(int $status, string $body, array $headers = []): void
{
    http_response_code($status);
    header('Content-Type: application/json; charset=utf-8');
    header('Cache-Control: no-store');
    header('X-Content-Type-Options: nosniff');
    header('Referrer-Policy: no-referrer');
    foreach ($headers as $name => $value) {
        header("$name: $value");
    }
    echo $body;
}

function fail(int $status, string $text, array $headers = []): void
{
    reply($status, encode(['error' => $text]), $headers);
}

/** The key the request carries. A custom header is used first: some hosts do not pass Authorization on to PHP. */
function key_sent(): string
{
    $key = trim($_SERVER['HTTP_X_SMARTRECORD_KEY'] ?? '');
    if ($key === '') {
        $auth = trim($_SERVER['HTTP_AUTHORIZATION'] ?? $_SERVER['REDIRECT_HTTP_AUTHORIZATION'] ?? '');
        if (preg_match('/^Bearer\s+(.+)$/i', $auth, $m)) {
            $key = trim($m[1]);
        }
    }
    return $key;
}

function handle(): void
{
    ini_set('display_errors', '0');  // a PHP warning must never end up inside the JSON
    // The "→ SmartRecord" bookmark runs on the Invisalign page: that site alone may call this API from a browser.
    if (in_array($_SERVER['HTTP_ORIGIN'] ?? '', CORS_ORIGINS, true)) {
        header('Access-Control-Allow-Origin: ' . $_SERVER['HTTP_ORIGIN']);
        header('Vary: Origin');
        header('Access-Control-Allow-Methods: GET, POST');
        header('Access-Control-Allow-Headers: X-SmartRecord-Key, If-Match, Content-Type');
        header('Access-Control-Expose-Headers: ETag');
        header('Access-Control-Max-Age: 600');
        if (($_SERVER['REQUEST_METHOD'] ?? '') === 'OPTIONS') {
            http_response_code(204);
            return;
        }
    }
    try {
        $settings = settings();
        $method = $_SERVER['REQUEST_METHOD'] ?? 'GET';
        if ($method !== 'GET' && $method !== 'POST') {
            fail(405, 'use GET to read the list and POST to replace it', ['Allow' => 'GET, POST']);
            return;
        }
        $raw = '';
        if ($method === 'POST') {
            if ((int) ($_SERVER['CONTENT_LENGTH'] ?? 0) > MAX_BODY) {
                fail(413, 'the list is too big');
                return;
            }
            $raw = (string) file_get_contents('php://input', false, null, 0, MAX_BODY + 1);
            if (strlen($raw) > MAX_BODY) {
                fail(413, 'the list is too big');
                return;
            }
        }
        $address = client_id();
        $now = time();
        $wait = seconds_to_wait($settings['data_dir'], $address, $now);
        if ($wait > 0) {  // before the key is looked at: a block that let the right key through would be no block
            $minutes = (int) ceil($wait / 60);
            fail(429, 'too many wrong keys from this address: try again in ' . $minutes
                . ($minutes === 1 ? ' minute' : ' minutes'), ['Retry-After' => (string) $wait]);
            return;
        }
        $sent = key_sent();
        if (!hash_equals($settings['key'], $sent)) {
            if ($sent !== '') {  // no key at all is not a guess
                note_wrong_key($settings['data_dir'], $address, $sent, $now);
            }
            fail(401, 'the key is missing or wrong', ['WWW-Authenticate' => 'Bearer realm="SmartRecord"']);
            return;
        }
        $doc = $_GET['doc'] ?? 'list';  // after the key: what is not for everybody is not described to everybody
        if (!is_string($doc) || !isset(DOCS[$doc])) {
            fail(400, 'unknown document: leave "doc" out for the meeting list, or use doc=settings');
            return;
        }
        if ($method === 'GET') {
            [$body, $revision] = read_list($settings['data_dir'], $doc);
            reply(200, $body, ['ETag' => $revision]);
            return;
        }
        $expected = $_SERVER['HTTP_IF_MATCH'] ?? '';
        if ($expected === '') {
            fail(428, 'If-Match is required: send the ETag of what the change was made on');
            return;
        }
        try {
            $data = json_decode($raw, false, 512, JSON_THROW_ON_ERROR);
            check_doc($doc, $data);
        } catch (JsonException | BadList $e) {
            fail(400, 'this is not ' . DOCS[$doc]['what'] . ': ' . $e->getMessage());
            return;
        }
        $saved = replace_list($settings['data_dir'], $data, $expected, $doc);
        if ($saved === null) {
            fail(412, 'the ' . DOCS[$doc]['name'] . ' changed in the meantime (another computer, or another browser): '
                . 'read it again and redo the change');
            return;
        }
        reply(200, $saved[0], ['ETag' => $saved[1]]);
    } catch (SetupError $e) {
        fail(503, $e->getMessage());
    } catch (DamagedList $e) {
        fail(500, $e->getMessage());
    } catch (Throwable $e) {
        error_log('SmartRecord api.php: ' . $e);
        fail(500, 'the server could not do that: see the error log of the web site');
    }
}

if (PHP_SAPI !== 'cli') {  // included by a command-line script (the tests), the file only defines its functions
    handle();
}
