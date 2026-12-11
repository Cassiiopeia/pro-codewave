// semgrep 규칙 예시: ruleid = 잡아야 함, ok = 잡으면 안 됨
fn client(builder: ClientBuilder) {
    // ruleid: generic.tls-verify-disabled
    let a = builder.danger_accept_invalid_certs(true);
    // ruleid: generic.tls-verify-disabled
    let b = builder.danger_accept_invalid_hostnames(true);
    // ok: generic.tls-verify-disabled
    let c = builder.danger_accept_invalid_certs(false);
    // ok: generic.tls-verify-disabled
    let d = "danger_accept_invalid_certs(true)";
}
