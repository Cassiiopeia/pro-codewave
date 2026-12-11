<?php
// semgrep 규칙 예시: ruleid = 잡아야 함, ok = 잡으면 안 됨
function run($input, $runner, $handle) {
    // ruleid: generic.dynamic-eval
    eval($input);
    // ruleid: generic.dynamic-eval
    eval($runner);
    // ok: generic.dynamic-eval
    eval("return 1;");
    // ok: generic.dynamic-eval
    $help = "never eval(input)";

    // ruleid: generic.os-command
    shell_exec($input);
    // ruleid: generic.os-command
    system($input);
    // ok: generic.os-command
    system("uptime");
    // ok: generic.os-command
    $runner->system($input);

    // ruleid: generic.tls-verify-disabled
    curl_setopt($handle, CURLOPT_SSL_VERIFYPEER, false);
    // ruleid: generic.tls-verify-disabled
    curl_setopt($handle, CURLOPT_SSL_VERIFYHOST, 0);
    // ok: generic.tls-verify-disabled
    curl_setopt($handle, CURLOPT_SSL_VERIFYPEER, true);
    // ok: generic.tls-verify-disabled
    $help = "CURLOPT_SSL_VERIFYPEER, false";
}
