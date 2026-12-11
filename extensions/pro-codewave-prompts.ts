import * as os from "node:os";
import * as path from "node:path";
import type { ExtensionAPI } from "@earendil-works/pi-coding-agent";

// jiti loads extensions as CommonJS and injects __dirname; import.meta breaks jiti CJS transpilation.
declare const __dirname: string;

const PACKAGE_ROOT = path.resolve(__dirname, "..");

function resolveCodeboardingHome(): string {
  const envHome = (process.env.PROCODEWAVE_HOME || "").trim();
  return envHome ? path.resolve(envHome) : path.join(os.homedir(), ".pro-codewave");
}

function resolveCodeboardingCmd(): string {
  const home = resolveCodeboardingHome();
  return process.platform === "win32"
    ? path.join(home, "bin", "procodewave.cmd")
    : path.join(home, "bin", "procodewave");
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
          `procodewave is ${enabled ? "ON" : "OFF"} (pkg=${PACKAGE_ROOT}, home=${resolveCodeboardingHome()})`,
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
    const cbCmd = resolveCodeboardingCmd();
    const skillPath = path.join(PACKAGE_ROOT, "skills", "procodewave", "SKILL.md");
    const guidance = [
      "## ProCodeWave Assistant",
      `- **CLI Runner:** \`${cbCmd}\` (fallback: \`PYTHONPATH="${PACKAGE_ROOT}" python -m procodewave\`)`,
      `- **사전 참조 (설계·신규 작성·리팩터링·라이브러리 선택 시):** \`pro-codewave cache-dir\`로 현재 저장소의 공용 캐시 경로를 확인한 뒤 \`endpoint_mapping.json\`, \`sql_mapping.json\`, \`joern_callgraph.json\`과 저장소 의존성을 먼저 확인해 기존 호출 경로·SQL·형제 핸들러·보유 라이브러리 재사용 가능 여부를 점검하세요.`,
      `- **변경 검증 (코드 작성·추가·수정·리팩터링·리뷰 시):** \`pro-codewave check --pre-commit\`을 실행하고 \`${skillPath}\`의 4대 자가 반론 게이트 및 보안 평가 기준으로 사이드이펙트를 점검하세요. (인덱스 미생성 시 \`pro-codewave init\` 실행 안내 후 \`git grep\` 폴백 사용)`,
      `- **결함 수정 시 추가 결함 방지:** 단일 지점만 수정하지 말고 메서드 전 구간(진입부~폴백) null·예외 가드와 병렬 모듈·형제 경로(\`Controller → Service → DAO\`)의 동일 누락 여부를 \`git grep\`으로 동반 점검하세요.`,
    ].join("\n");

    const base = event?.systemPrompt ? `${event.systemPrompt}\n\n` : "";
    return {
      systemPrompt: `${base}${guidance}`,
    };
  });
}
