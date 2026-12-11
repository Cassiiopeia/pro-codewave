// TypeScript 예시: ruleid = 잡아야 함, ok = 잡으면 안 됨
import { exec } from "child_process";
import https from "https";

export function run(userInput: string, name: string): void {
  // ruleid: generic.dynamic-eval
  eval(userInput);
  // semgrep-only
  // ruleid: generic.os-command
  exec(`ping ${name}`);
  // ok: generic.os-command
  exec("uptime");
  // ruleid: generic.tls-verify-disabled
  new https.Agent({ keepAlive: true, rejectUnauthorized: false });
  // ok: generic.tls-verify-disabled
  new https.Agent({ keepAlive: true });
}
