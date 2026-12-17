<?php
// Copy this file to config.php (in the same folder) and fill it in.
// config.php is a PHP file that prints nothing: nobody can read it from the web.
return [
    // The key that SmartRecord and the web page must send: at least 16 letters and digits, 32 random ones is good.
    // Put it between the quotes. Anybody who has it can read and change the meeting list.
    'key' => '',

    // Where the meeting list is kept. Without this line: the "data" folder next to api.php.
    // A folder above your web folder is even safer, for example '/home/YOUR-CPANEL-USER/smartrecord-data'.
    // 'data_dir' => '/home/YOUR-CPANEL-USER/smartrecord-data',

    // The time zone the meeting times are in (the one of your computers): the notifications on the phones need it.
    'timezone' => 'Europe/Paris',
];
