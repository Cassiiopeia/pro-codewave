// semgrep 규칙 예시: ruleid = 잡아야 함, ok = 잡으면 안 됨
func configure(policy: SecurityPolicy) {
    // semgrep-only
    // ruleid: generic.tls-verify-disabled
    policy.allowInvalidCertificates = true
    // semgrep-only
    // ruleid: generic.tls-verify-disabled
    policy.validatesDomainName = false
    // ok: generic.tls-verify-disabled
    policy.allowInvalidCertificates = false
    // ok: generic.tls-verify-disabled
    let help = "allowInvalidCertificates = true"
}
