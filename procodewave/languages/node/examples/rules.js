// semgrep 규칙 예시: ruleid = 잡아야 함, ok = 잡으면 안 됨
const { exec, execSync } = require("child_process");

function dynamicEval(userInput, runner) {
  // ruleid: generic.dynamic-eval
  eval(userInput);
  // semgrep-only
  // ruleid: generic.dynamic-eval
  new Function("a", userInput);
  // ok: generic.dynamic-eval
  eval("1 + 1");
  // ok: generic.dynamic-eval
  runner.eval(userInput);
  // ok: generic.dynamic-eval
  const helpText = "never call eval(userInput)";
  // ok: generic.dynamic-eval
  // eval(userInput)
}

function osCommand(name, pattern) {
  // semgrep-only
  // ruleid: generic.os-command
  exec("ping " + name);
  // semgrep-only
  // ruleid: generic.os-command
  execSync(`ls ${name}`);
  // ok: generic.os-command
  execSync("git status");
  // ok: generic.os-command
  pattern.exec(name);
}

function tls(https) {
  // ruleid: generic.tls-verify-disabled
  new https.Agent({ rejectUnauthorized: false });
  // ruleid: generic.tls-verify-disabled
  process.env.NODE_TLS_REJECT_UNAUTHORIZED = "0";
  // ok: generic.tls-verify-disabled
  new https.Agent({ rejectUnauthorized: true });
  // ok: generic.tls-verify-disabled
  const helpText = "never set rejectUnauthorized: false";
}
