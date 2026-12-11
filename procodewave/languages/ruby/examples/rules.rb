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
  # ruleid: ruby.tls-verify-none
  http.verify_mode = OpenSSL::SSL::VERIFY_NONE
  # semgrep-only
  # ruleid: ruby.tls-verify-none
  options = { verify_mode: OpenSSL::SSL::VERIFY_NONE }
  # ok: ruby.tls-verify-none
  http.verify_mode = OpenSSL::SSL::VERIFY_PEER
  # ok: ruby.tls-verify-none
  help_text = "VERIFY_NONE"
end
