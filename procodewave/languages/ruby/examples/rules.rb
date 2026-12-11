# semgrep 규칙 예시: ruleid = 잡아야 함, ok = 잡으면 안 됨
def run(input, http, runner)
  # ruleid: generic.dynamic-eval
  eval(input)
  # ruleid: generic.dynamic-eval
  eval(http)
  # ok: generic.dynamic-eval
  eval("1 + 1")
  # ok: generic.dynamic-eval
  runner.eval(input)

  # semgrep-only
  # ruleid: generic.tls-verify-disabled
  http.verify_mode = OpenSSL::SSL::VERIFY_NONE
  # semgrep-only
  # ruleid: generic.tls-verify-disabled
  options = { verify_mode: OpenSSL::SSL::VERIFY_NONE }
  # ok: generic.tls-verify-disabled
  http.verify_mode = OpenSSL::SSL::VERIFY_PEER
  # ok: generic.tls-verify-disabled
  help_text = "VERIFY_NONE"
end
