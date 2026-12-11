// semgrep 규칙 예시: ruleid = 잡아야 함, ok = 잡으면 안 됨
class Rules {
    void Run(HttpClientHandler handler) {
        // semgrep-only
        // ruleid: generic.tls-verify-disabled
        handler.ServerCertificateCustomValidationCallback = (a, b, c, d) => true;
        // semgrep-only
        // ruleid: generic.tls-verify-disabled
        handler.ServerCertificateCustomValidationCallback = HttpClientHandler.DangerousAcceptAnyServerCertificateValidator;
        // ok: generic.tls-verify-disabled
        handler.ServerCertificateCustomValidationCallback = (a, b, c, d) => d == SslPolicyErrors.None;
        // ok: generic.tls-verify-disabled
        var help = "ServerCertificateCustomValidationCallback = true";
    }
}
