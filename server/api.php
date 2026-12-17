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
    $zone = is_array($config) ? ($config['timezone'] ?? 'Europe/Paris') : 'Europe/Paris';
    if (!is_string($zone) || !in_array($zone, timezone_identifiers_list(), true)) {
        throw new SetupError('timezone in config.php must be a timezone name, for example Europe/Paris');
    }
    return ['key' => $key, 'timezone' => $zone,
        'data_dir' => rtrim(is_string($dir) && $dir !== '' ? $dir : __DIR__ . '/data', '/\\')];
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

// -- notifications on the phones ----------------------------------------------------------------------------------
//
// A phone that installed the page (Add to Home screen) subscribes to Web Push: the browser gives a subscription
// (where to send, and the keys to encrypt with), and api.php stores it in data/push.php, next to the list. Every minute
// a cron job runs `php api.php notify` (command line only, never the web): for each meeting whose next start is less
// than the chosen number of minutes away, each subscribed phone gets one notification. Nothing is sent twice for the
// same start, which is remembered in the same file. The keys are made on the first use (VAPID, the standard that
// proves the server to the push service); no library is needed: PHP's openssl and curl do the work.

const PUSH_FILE = 'push.php';
const PUSH_CONTACT = 'https://github.com/bogdancs92/SmartRecord';  // where a push service may write about this server
const PUSH_TTL = 3600;             // seconds a push service keeps a message for a phone that is off
const PUSH_JWT_SECONDS = 43200;    // how long a signature is valid (12 hours)
const PUSH_LEAD_MINUTES = [1, 60]; // the lead time a phone may choose
const PUSH_MEMORY = 172800;        // sent starts are remembered for two days

function b64url_encode(string $bin): string
{
    return rtrim(strtr(base64_encode($bin), '+/', '-_'), '=');
}

/** The bytes of a base64url text, or null when it is not one. */
function b64url_decode(string $text): ?string
{
    $bin = base64_decode(strtr($text, '-_', '+/') . str_repeat('=', (4 - strlen($text) % 4) % 4), true);
    return $bin === false ? null : $bin;
}

/** The public key of a P-256 key pair as the browsers use it: the 65 bytes of the uncompressed point. */
function ec_point($key): string
{
    $ec = openssl_pkey_get_details($key)['ec'] ?? null;
    if (!is_array($ec)) {
        throw new RuntimeException('the push keys cannot be read: the openssl extension is needed');
    }
    return "\x04" . str_pad($ec['x'], 32, "\0", STR_PAD_LEFT) . str_pad($ec['y'], 32, "\0", STR_PAD_LEFT);
}

function new_ec_key()
{
    $key = openssl_pkey_new(['curve_name' => 'prime256v1', 'private_key_type' => OPENSSL_KEYTYPE_EC]);
    if ($key === false) {
        throw new RuntimeException('the push keys cannot be made: the openssl extension of PHP is needed');
    }
    return $key;
}

/** What is kept for the push service: the keys, the phones and the starts already sent. Call with the lock held. */
function push_state(string $dir): array
{
    $state = ['vapid' => null, 'subscriptions' => [], 'sent' => []];
    $file = $dir . '/' . PUSH_FILE;
    if (!is_file($file)) {
        return $state;
    }
    $text = @file_get_contents($file);
    if ($text === false) {
        throw new DamagedList('the stored notifications cannot be read');
    }
    if (strncmp($text, GUARD, strlen(GUARD)) === 0) {
        $text = (string) substr($text, strlen(GUARD));
    }
    $found = json_decode($text, true);
    if (!is_array($found)) {  // never replaced by an empty one: that would forget the keys of the phones
        throw new DamagedList('the stored notifications cannot be used: fix or delete data/' . PUSH_FILE);
    }
    return array_merge($state, $found);
}

/** Writes the state in one step. Call with the lock held. */
function push_save(string $dir, array $state): void
{
    $file = $dir . '/' . PUSH_FILE;
    $temp = $dir . '/push.tmp.php';
    if (file_put_contents($temp, GUARD . json_encode($state, JSON_THROW_ON_ERROR | JSON_UNESCAPED_SLASHES)) === false
        || !rename($temp, $file)) {
        @unlink($temp);
        throw new RuntimeException('the notifications could not be saved');
    }
}

/** The public key the phones subscribe with; the keys are made the first time. Call with the lock held. */
function push_keys(string $dir, array &$state): array
{
    if (!is_array($state['vapid'] ?? null)) {
        $key = new_ec_key();
        openssl_pkey_export($key, $pem);
        $state['vapid'] = ['private' => $pem, 'public' => b64url_encode(ec_point($key))];
        push_save($dir, $state);
    }
    return $state['vapid'];
}

/** The DER of a P-256 signature (SEQUENCE of two INTEGERs) as the 64 raw bytes JWT wants. */
function der_to_raw(string $der): string
{
    $raw = '';
    $pos = 2;  // a P-256 signature is shorter than 128 bytes: the short length form
    for ($i = 0; $i < 2; $i++) {
        $len = ord($der[$pos + 1]);
        $raw .= str_pad(ltrim(substr($der, $pos + 2, $len), "\0"), 32, "\0", STR_PAD_LEFT);
        $pos += 2 + $len;
    }
    return $raw;
}

/** The Authorization header that proves to the push service that this server sent the message. */
function vapid_authorization(string $endpoint, array $vapid, int $now): string
{
    $url = parse_url($endpoint);
    $audience = $url['scheme'] . '://' . $url['host'] . (isset($url['port']) ? ':' . $url['port'] : '');
    $input = b64url_encode(json_encode(['typ' => 'JWT', 'alg' => 'ES256']))
        . '.' . b64url_encode(json_encode(['aud' => $audience, 'exp' => $now + PUSH_JWT_SECONDS, 'sub' => PUSH_CONTACT]));
    $key = openssl_pkey_get_private($vapid['private']);
    if ($key === false || !openssl_sign($input, $der, $key, OPENSSL_ALGO_SHA256)) {
        throw new RuntimeException('the push message cannot be signed');
    }
    return 'vapid t=' . $input . '.' . b64url_encode(der_to_raw($der)) . ', k=' . $vapid['public'];
}

/** The body of a push message, encrypted for one phone (RFC 8291, aes128gcm). */
function push_encrypt(string $payload, string $p256dh, string $auth): string
{
    $phone = b64url_decode($p256dh);
    $secret = b64url_decode($auth);
    if ($phone === null || strlen($phone) !== 65 || $phone[0] !== "\x04" || $secret === null || strlen($secret) !== 16) {
        throw new RuntimeException('the phone sent keys that do not fit');
    }
    $spki = hex2bin('3059301306072a8648ce3d020106082a8648ce3d030107034200') . $phone;
    $phoneKey = openssl_pkey_get_public("-----BEGIN PUBLIC KEY-----\n"
        . chunk_split(base64_encode($spki), 64, "\n") . "-----END PUBLIC KEY-----\n");
    $ephemeral = new_ec_key();
    $ephemeralPoint = ec_point($ephemeral);
    $shared = openssl_pkey_derive($phoneKey, $ephemeral, 32);
    $ikm = hash_hkdf('sha256', $shared, 32, "WebPush: info\0" . $phone . $ephemeralPoint, $secret);
    $salt = random_bytes(16);
    $cek = hash_hkdf('sha256', $ikm, 16, "Content-Encoding: aes128gcm\0", $salt);
    $nonce = hash_hkdf('sha256', $ikm, 12, "Content-Encoding: nonce\0", $salt);
    $cipher = openssl_encrypt($payload . "\x02", 'aes-128-gcm', $cek, OPENSSL_RAW_DATA, $nonce, $tag, '', 16);
    if ($cipher === false) {
        throw new RuntimeException('the push message cannot be encrypted');
    }
    return $salt . pack('N', 4096) . chr(strlen($ephemeralPoint)) . $ephemeralPoint . $cipher . $tag;
}

/** Sends one message; returns the HTTP status (0 when the push service cannot be reached). */
function push_post(string $endpoint, string $body, array $headers): int
{
    if (function_exists('curl_init')) {
        $curl = curl_init($endpoint);
        curl_setopt_array($curl, [CURLOPT_POST => true, CURLOPT_POSTFIELDS => $body, CURLOPT_HTTPHEADER => $headers,
            CURLOPT_RETURNTRANSFER => true, CURLOPT_TIMEOUT => 10]);
        curl_exec($curl);
        $status = (int) curl_getinfo($curl, CURLINFO_RESPONSE_CODE);
        curl_close($curl);
        return $status;
    }
    $context = stream_context_create(['http' => ['method' => 'POST', 'header' => implode("\r\n", $headers),
        'content' => $body, 'timeout' => 10, 'ignore_errors' => true]]);
    @file_get_contents($endpoint, false, $context);
    return (int) substr($http_response_header[0] ?? 'HTTP/1.1 0', 9, 3);
}

/** Sends $message (title, body, tag, url) to one phone; returns the HTTP status. */
function push_send(array $phone, array $message, array $vapid, int $now): int
{
    $headers = ['TTL: ' . PUSH_TTL, 'Urgency: high', 'Content-Encoding: aes128gcm',
        'Content-Type: application/octet-stream', 'Authorization: ' . vapid_authorization($phone['endpoint'], $vapid, $now)];
    return push_post($phone['endpoint'], push_encrypt(json_encode($message, JSON_UNESCAPED_UNICODE), $phone['p256dh'],
        $phone['auth']), $headers);
}

/** The start of a meeting as seconds on the clock of the meeting list (the wall clock, read as UTC). */
function wall_start(string $text): int
{
    return (new DateTimeImmutable($text, new DateTimeZone('UTC')))->getTimestamp();
}

/** When the meeting starts next, on the same clock, or null when it is over: the same rules as nextStart in index.php. */
function next_start(stdClass $meeting, int $wall): ?int
{
    $day = 86400;
    $start = wall_start($meeting->start);
    $repeat = $meeting->repeat ?? 'once';
    if ($repeat === 'weekdays') {
        $at = max($start, $wall - $wall % $day + $start % $day);
        if ($at < $wall) {
            $at += $day;
        }
        while (in_array((int) gmdate('w', $at), [0, 6], true)) {
            $at += $day;
        }
        return $at;
    }
    $days = ['daily' => 1, 'weekly' => 7, 'biweekly' => 14][$repeat] ?? 0;
    if ($days === 0) {
        return $start >= $wall ? $start : null;
    }
    $step = $days * $day;
    return $start >= $wall ? $start : $start + $step * (int) ceil(($wall - $start) / $step);
}

/** A phone is kept by a short hash of its push endpoint. */
function phone_id(string $endpoint): string
{
    return substr(hash('sha256', $endpoint), 0, 32);
}

/** The subscription a phone sent (its endpoint and keys) and the lead time it chose, checked. */
function push_phone(array $body, int $now): array
{
    $sub = $body['subscription'] ?? null;
    $endpoint = is_array($sub) ? ($sub['endpoint'] ?? '') : '';
    $keys = is_array($sub) ? ($sub['keys'] ?? null) : null;
    if (!is_string($endpoint) || strlen($endpoint) > 2048 || strncmp($endpoint, 'https://', 8) !== 0
        || !is_array($keys) || !is_string($keys['p256dh'] ?? null) || !is_string($keys['auth'] ?? null)) {
        throw new BadList('the subscription of the phone is not what the browser gives');
    }
    $minutes = $body['minutes'] ?? null;
    if (!is_int($minutes) || $minutes < PUSH_LEAD_MINUTES[0] || $minutes > PUSH_LEAD_MINUTES[1]) {
        throw new BadList('"minutes" must be a whole number of minutes, from 1 to 60');
    }
    return ['id' => phone_id($endpoint), 'endpoint' => $endpoint, 'p256dh' => $keys['p256dh'], 'auth' => $keys['auth'],
        'minutes' => $minutes, 'added' => $now];
}

/** The page's requests for ?push=...: key (the public key), subscribe, unsubscribe and test. */
function handle_push(string $dir, string $action, string $method, string $raw, int $now): void
{
    if ($action === 'key' && $method === 'GET') {
        $key = with_lock($dir, true, function () use ($dir): string {
            $state = push_state($dir);
            return push_keys($dir, $state)['public'];
        });
        reply(200, encode(['key' => $key]));
        return;
    }
    if ($method !== 'POST') {
        fail(405, 'use GET for ?push=key and POST for the other notification requests', ['Allow' => 'GET, POST']);
        return;
    }
    if (!in_array($action, ['subscribe', 'unsubscribe', 'test'], true)) {
        fail(400, 'unknown notification request: use key, subscribe, unsubscribe or test');
        return;
    }
    try {
        $body = json_decode($raw, true, 512, JSON_THROW_ON_ERROR);
        if (!is_array($body)) {
            throw new BadList('the request must be a JSON object');
        }
        if ($action === 'unsubscribe') {
            $endpoint = $body['endpoint'] ?? '';
            if (!is_string($endpoint)) {
                throw new BadList('"endpoint" must be text');
            }
            with_lock($dir, true, function () use ($dir, $endpoint): void {
                $state = push_state($dir);
                unset($state['subscriptions'][phone_id($endpoint)]);
                push_save($dir, $state);
            });
            reply(200, encode(['ok' => true]));
            return;
        }
        $phone = push_phone($body, $now);
        if ($action === 'subscribe') {
            with_lock($dir, true, function () use ($dir, $phone): void {
                $state = push_state($dir);
                push_keys($dir, $state);
                $state['subscriptions'][$phone['id']] = $phone;
                push_save($dir, $state);
            });
            reply(200, encode(['ok' => true]));
            return;
        }
        // test: one message to this phone only
        $vapid = with_lock($dir, true, function () use ($dir): array {
            $state = push_state($dir);
            return push_keys($dir, $state);
        });
        $status = push_send($phone, ['title' => 'SmartRecord', 'body' => 'Notifications are on for this phone.',
            'tag' => 'test'], $vapid, $now);
        if ($status < 200 || $status > 299) {
            fail(502, 'the push service did not take the message (answer ' . $status . '): turn the notifications off and on');
            return;
        }
        reply(200, encode(['ok' => true]));
    } catch (JsonException | BadList $e) {
        fail(400, $e->getMessage());
    }
}

/**
 * Sends the notifications that are due: each phone, for each meeting whose next start is within the minutes the phone
 * chose and has not been announced yet. Command line only (`php api.php notify`, once a minute). Returns the lines to
 * print.
 */
function push_notify(string $dir, string $zone, int $now): array
{
    return with_lock($dir, true, function () use ($dir, $zone, $now): array {
        $state = push_state($dir);
        if ($state['subscriptions'] === []) {
            return ['no phone subscribed'];
        }
        $vapid = push_keys($dir, $state);
        $meetings = load_list($dir, 'list')->meetings;
        $wall = $now + (new DateTimeZone($zone))->getOffset(new DateTimeImmutable('@' . $now));
        $report = [];
        foreach ($state['subscriptions'] as $id => $phone) {
            foreach ($meetings as $meeting) {
                $at = next_start($meeting, $wall);
                if ($at === null || $at - $wall > $phone['minutes'] * 60) {
                    continue;
                }
                $mark = $phone['id'] . '|' . $meeting->id . '|' . $at;
                if (isset($state['sent'][$mark])) {
                    continue;
                }
                $minutes = max(0, (int) ceil(($at - $wall) / 60));
                $message = [
                    'title' => $minutes === 0 ? $meeting->title . ': starting now'
                        : $meeting->title . ': in ' . $minutes . ' min',
                    'body' => gmdate('H:i', $at) . (($meeting->computer ?? '') !== '' ? ' · ' . $meeting->computer : ''),
                    'tag' => $meeting->id . '|' . $at,
                    'url' => './',
                ];
                $status = push_send($phone, $message, $vapid, $now);
                if ($status >= 200 && $status <= 299) {
                    $state['sent'][$mark] = $now;
                    $report[] = 'sent to ' . substr($id, 0, 8) . ': ' . $message['title'];
                } elseif ($status === 404 || $status === 410) {  // the phone removed the notifications: forget it
                    unset($state['subscriptions'][$id]);
                    $report[] = 'phone ' . substr($id, 0, 8) . ' is gone: removed';
                    break;
                } else {
                    $report[] = 'not sent to ' . substr($id, 0, 8) . ' (answer ' . $status . '): tried again next minute';
                }
            }
        }
        foreach ($state['sent'] as $mark => $when) {
            if ($when < $now - PUSH_MEMORY) {
                unset($state['sent'][$mark]);
            }
        }
        push_save($dir, $state);
        return $report === [] ? ['nothing due'] : $report;
    });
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
        if (isset($_GET['push'])) {  // the notifications on the phones (see handle_push)
            handle_push($settings['data_dir'], (string) $_GET['push'], $method, $raw, $now);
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
if (PHP_SAPI === 'cli' && ($argv[1] ?? '') === 'notify') {  // cron: php api.php notify, once a minute
    try {
        $settings = settings();
        foreach (push_notify($settings['data_dir'], $settings['timezone'], time()) as $line) {
            echo $line, "\n";
        }
    } catch (Throwable $e) {
        fwrite(STDERR, 'notify: ' . $e->getMessage() . "\n");
        exit(1);
    }
}
