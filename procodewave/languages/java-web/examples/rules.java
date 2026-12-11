// semgrep 규칙 예시: ruleid = 잡아야 함, ok = 잡으면 안 됨
class Rules {
    void osCommand(String host) throws Exception {
        // semgrep-only
        // ruleid: generic.os-command
        Runtime.getRuntime().exec("ping " + host);
        // ruleid: generic.os-command
        Runtime.getRuntime().exec(host);
        // ok: generic.os-command
        Runtime.getRuntime().exec("uptime");
        // ok: generic.os-command
        String help = "Runtime.getRuntime().exec(host)";
    }

    void tls(Object builder) {
        // ruleid: java.noop-hostname-verifier
        use(NoopHostnameVerifier.INSTANCE);
        // ruleid: java.noop-hostname-verifier
        verifier(NoopHostnameVerifier.INSTANCE);
        // ok: java.noop-hostname-verifier
        use(new DefaultHostnameVerifier());
        // ok: java.noop-hostname-verifier
        String name = "NoopHostnameVerifier.INSTANCE";
        // ruleid: generic.tls-verify-disabled
        use(ALLOW_ALL_HOSTNAME_VERIFIER);
        // ruleid: generic.tls-verify-disabled
        use(SSLConnectionSocketFactory.ALLOW_ALL_HOSTNAME_VERIFIER);
        // ok: generic.tls-verify-disabled
        use(new DefaultHostnameVerifier());
        // ok: generic.tls-verify-disabled
        String help = "ALLOW_ALL_HOSTNAME_VERIFIER";
    }
}
