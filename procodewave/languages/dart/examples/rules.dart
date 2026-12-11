// semgrep 규칙 예시: ruleid = 잡아야 함, ok = 잡으면 안 됨
void configure(HttpClient client, HttpClient other) {
  // semgrep-only
  // ruleid: generic.tls-verify-disabled
  client.badCertificateCallback = (cert, host, port) => true;
  // semgrep-only
  // ruleid: generic.tls-verify-disabled
  other.badCertificateCallback = (X509Certificate cert, String host, int port) => true;
  // ok: generic.tls-verify-disabled
  client.badCertificateCallback = (cert, host, port) => false;
  // ok: generic.tls-verify-disabled
  var help = "badCertificateCallback = true";
}
