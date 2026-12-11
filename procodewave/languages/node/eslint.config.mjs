// 내장 eslint 설정: 저장소 설정 대신 사용, 오탐이 적은 결함 규칙만
import { createRequire } from "node:module";

// 설치 폴더로 복사해 실행 (플러그인을 그곳에서 찾음)
const security = createRequire(import.meta.url)("eslint-plugin-security");

const rules = Object.fromEntries(
  [
    "getter-return",
    "no-compare-neg-zero",
    "no-dupe-args",
    "no-dupe-else-if",
    "no-dupe-keys",
    "no-duplicate-case",
    "no-self-assign",
    "no-unreachable",
    "no-unsafe-negation",
    "use-isnan",
    "valid-typeof",
    "security/detect-bidi-characters",
    "security/detect-disable-mustache-escape",
    "security/detect-pseudoRandomBytes",
  ].map((name) => [name, "warn"]),
);

export default [
  {
    files: ["**/*.js", "**/*.jsx", "**/*.mjs", "**/*.cjs"],
    plugins: { security },
    languageOptions: { ecmaVersion: "latest", parserOptions: { ecmaFeatures: { jsx: true } } },
    rules,
  },
  { files: ["**/*.cjs"], languageOptions: { sourceType: "commonjs" } },
];
