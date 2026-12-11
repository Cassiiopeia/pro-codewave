// Kotlin 예시: ruleid = 잡아야 함, ok = 잡으면 안 됨
fun run(host: String) {
    // ruleid: generic.os-command
    Runtime.getRuntime().exec(host)
    // ok: generic.os-command
    Runtime.getRuntime().exec("uptime")
    // ruleid: generic.tls-verify-disabled
    use(SSLConnectionSocketFactory.ALLOW_ALL_HOSTNAME_VERIFIER)
    // ok: generic.tls-verify-disabled
    use("ALLOW_ALL_HOSTNAME_VERIFIER")
}
