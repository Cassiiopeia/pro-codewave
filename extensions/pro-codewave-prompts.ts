import * as os from "node:os";
import * as path from "node:path";
import type { ExtensionAPI } from "@earendil-works/pi-coding-agent";

// jiti loads extensions as CommonJS and injects __dirname; import.meta breaks jiti CJS transpilation.
declare const __dirname: string;

const PACKAGE_ROOT = path.resolve(__dirname, "..");

function resolveHome(): string {
  const envHome = (process.env.PROCODEWAVE_HOME || "").trim();
  return envHome ? path.resolve(envHome) : path.join(os.homedir(), ".pro-codewave");
}

function resolveCommand(): string {
  const home = resolveHome();
  return process.platform === "win32"
    ? path.join(home, "bin", "pro-codewave.cmd")
    : path.join(home, "bin", "pro-codewave");
}

export default function assistDevExtension(pi: ExtensionAPI) {
  let enabled = true;

  const refreshStatus = (ctx: { ui?: any }) => {
    ctx?.ui?.setStatus?.("procodewave", enabled ? "procodewave: ON" : "procodewave: OFF");
  };

  pi.on("session_start", async (_event, ctx) => {
    refreshStatus(ctx);
  });

  pi.registerCommand("procodewave", {
    description: "Show procodewave (ProCodeWave) status and toggle enable/disable (on|off|status)",
    handler: async (args, ctx) => {
      const cmd = (args || "").trim().toLowerCase();
      if (cmd === "status") {
        ctx?.ui?.notify?.(
          `pro-codewave is ${enabled ? "ON" : "OFF"} (pkg=${PACKAGE_ROOT}, home=${resolveHome()})`,
          "info",
        );
        return;
      }
      if (cmd === "on" || cmd === "enable") {
        enabled = true;
      } else if (cmd === "off" || cmd === "disable") {
        enabled = false;
      } else {
        enabled = !enabled;
      }
      refreshStatus(ctx);
      pi.appendEntry("procodewave-state", { enabled });
      ctx?.ui?.notify?.(`procodewave ${enabled ? "enabled" : "disabled"}`, "info");
    },
  });

  // ponytail: lightweight prompt injection only — no synchronous python/git spawn per turn.
  pi.on("before_agent_start", async (event) => {
    if (!enabled) {
      return;
    }
    const command = resolveCommand();
    const skillPath = path.join(PACKAGE_ROOT, "skills", "pro-codewave", "SKILL.md");
    const guidance = [
      "## ProCodeWave Assistant",
      `- **CLI Runner:** \`${command}\` (fallback: \`python "${PACKAGE_ROOT}/procodewave/launch.py"\`)`,
      `- **Before designing, writing new code, refactoring or choosing a library:** find the shared cache with \`pro-codewave cache-dir\`, then read \`endpoint_mapping.json\`, \`sql_mapping.json\`, \`joern_callgraph.json\` and the repository dependencies to reuse existing call paths, SQL, sibling handlers and libraries.`,
      `- **After changing or reviewing code:** run \`pro-codewave check --pre-commit\` and check side effects with the self-rebuttal gates and security criteria in \`${skillPath}\`. Without an index, suggest \`pro-codewave init\` and continue with \`git grep\`.`,
      `- **When fixing a defect:** do not patch one spot only. Check null and exception guards through the whole method, and use \`git grep\` to find the same omission in parallel modules and sibling paths (\`Controller → Service → DAO\`).`,
    ].join("\n");

    const base = event?.systemPrompt ? `${event.systemPrompt}\n\n` : "";
    return {
      systemPrompt: `${base}${guidance}`,
    };
  });
}
