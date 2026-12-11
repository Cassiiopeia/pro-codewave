#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""LLM based side-effect / defect review of a single commit diff (stdlib only)."""

import json
import re
import urllib.error
import urllib.request
from typing import Callable, Dict, List, Optional, Tuple

from procodewave.llm_cli import call_cli

ANTHROPIC_DEFAULT_URL = "https://api.anthropic.com"
ANTHROPIC_DEFAULT_MODEL = "claude-sonnet-4-5"
ANTHROPIC_VERSION = "2023-06-01"
ANTHROPIC_MAX_TOKENS = 8000
OPENAI_DEFAULT_URL = "https://api.openai.com/v1"
OPENAI_DEFAULT_MODEL = "gpt-4.1"
HTTP_TIMEOUT_SEC = 300

SECTION1_HEADING = "## 1. 변경 요약 및 영향 범위"
SECTION2_HEADING = "## 2. 사이드이펙트 및 결함 분석"

_DEFECT_RE = re.compile(r"^### \[결함 \d+\]", re.MULTILINE)
_SECURITY_RE = re.compile(r"^### \[보안 주의 \d+\]", re.MULTILINE)
_SECTION1_RE = re.compile(r"^##[ \t]+1\.[ \t]*변경 요약", re.MULTILINE)
_SECTION2_RE = re.compile(r"^##[ \t]+2\.[ \t]*사이드이펙트", re.MULTILINE)

SYSTEM_PROMPT = """\
당신은 시니어 코드 리뷰어입니다. 주어진 커밋 diff 에서 **이 diff 가 새로 도입한** 기능 결함, 사이드이펙트, 보안 문제만 찾아냅니다. \
이전부터 존재하던 문제, 취향/스타일 지적, 추측성 지적은 포함하지 않습니다.

## 자가 반론 게이트 (모든 후보 결함에 반드시 적용)
1. 부모/호출자 가드 확인: 상위 호출부나 부모 메서드가 이미 null·예외·권한·입력 검증을 수행해 해당 위험을 막고 있지 않은가? 막고 있다면 폐기한다.
2. 신규 getter/필드 실사용 확인: 새로 추가된 getter/필드/설정값이 실제로 읽히고 쓰이는가? 사용되지 않는다면 결함이 아니다.
3. 복제된 형제 핸들러 확인: 같은 패턴으로 복제된 형제 컨트롤러/서비스/DAO/화면/모듈 중 이번 변경이 누락된 곳이 있는가? (있다면 결함으로 보고하고 누락 위치를 명시한다.)
4. 재현 가능성 확인: 실제 사용자 화면 조작·API 호출 흐름으로 재현 가능한가? 단, 보안 문제는 요청 변조(파라미터 위·변조, 권한 우회, 인젝션 등)로 재현 가능하면 인정한다. 재현 경로를 설명할 수 없으면 폐기한다.

diff 와 정적 분석 리포트에서 **코드 근거(파일, 줄, 실제 코드)** 를 제시할 수 없는 항목은 전부 폐기합니다. \
정적 분석 리포트는 힌트일 뿐이며 오탐이 포함될 수 있으므로 diff 로 직접 검증한 것만 채택합니다. 근거 없이 확신하지 마십시오.

## 출력 형식 (이 두 섹션만 출력, 서문·맺음말·코드펜스로 감싸기 금지, 한국어)

## 1. 변경 요약 및 영향 범위
- **변경 파일**: `a`, `b`
- **핵심 변경 내용**:
  - (무엇을 왜 바꿨는지)
- **정적 영향 범위**:
  - (진입점/연관 핸들러/화면 등)

---

## 2. 사이드이펙트 및 결함 분석

### [결함 1] <한 문장 제목>
- **대상 모듈**: `<모듈>`
- **위치**: `path` (lines a-b)
- **원인**: (왜 결함인지)
```java
<문제 코드 발췌, 결함이 있는 줄에 ❌ 주석 표시>
```
- **영향 범위**: (어떤 기능/사용자/데이터에 영향이 가는지)
- **검증 방법**:
  - 사전 조건: ...
  - 테스트 절차:
    1. ...
  - 기대 결과: ...

- 결함은 `### [결함 1]`, `### [결함 2]` ... 순번으로, 보안 문제는 `### [보안 주의 1]`, `### [보안 주의 2]` ... 순번으로 같은 필드 구성의 블록으로 작성합니다.
- 보고할 항목이 없으면 `## 2. 사이드이펙트 및 결함 분석` 아래에 `발견된 결함 없음` 한 줄만 씁니다.
- 코드 블록의 언어 태그는 실제 파일 언어(java, js, jsp, xml, sql, python 등)에 맞춥니다.
- 위 형식 외의 `### [결함` / `### [보안 주의` 제목 줄은 쓰지 않습니다.
"""


def _split_diff_by_file(diff_text: str) -> List[Tuple[str, str]]:
    """Split a unified git diff into (path, chunk) pairs on `diff --git` boundaries."""
    chunks: List[Tuple[str, str]] = []
    cur: List[str] = []
    cur_name = ""
    for line in diff_text.splitlines(keepends=True):
        if line.startswith("diff --git "):
            if cur:
                chunks.append((cur_name, "".join(cur)))
            cur = [line]
            m = re.match(r"diff --git a/(.*?) b/(.*)", line.rstrip("\r\n"))
            cur_name = m.group(2) if m else line.strip()
        else:
            cur.append(line)
    if cur:
        chunks.append((cur_name, "".join(cur)))
    return chunks


def truncate_diff(diff_text: str, max_chars: int) -> str:
    """Truncate on a file boundary; append a note listing omitted files."""
    if max_chars <= 0 or len(diff_text) <= max_chars:
        return diff_text
    chunks = _split_diff_by_file(diff_text)
    kept: List[str] = []
    omitted: List[str] = []
    used = 0
    for name, chunk in chunks:
        if not omitted and used + len(chunk) <= max_chars:
            kept.append(chunk)
            used += len(chunk)
        elif not kept and not omitted:
            # first file alone exceeds the limit: cut it hard
            kept.append(chunk[:max_chars])
            used = max_chars
            omitted.append(name + " (일부만 포함)")
        else:
            omitted.append(name)
    if not omitted:
        # no file-boundary structure; plain cut
        return diff_text[:max_chars] + "\n\n[... diff 가 {}자를 초과하여 이후 내용 생략됨 ...]\n".format(max_chars)
    note = "\n[... diff 크기 제한({}자) 초과로 다음 파일은 생략/일부만 포함됨: {} ...]\n".format(
        max_chars, ", ".join(omitted))
    text = "".join(kept)
    if not text.endswith("\n"):
        text += "\n"
    return text + note


def _build_user_message(diff_text: str, static_report_md: str, meta: dict, max_diff_chars: int) -> str:
    files = meta.get("changed_files") or []
    lines = [
        "# 커밋 메타",
        "- 저장소: {}".format(meta.get("repo", "")),
        "- 브랜치: {}".format(meta.get("branch", "")),
        "- 커밋: {}".format(meta.get("sha", "")),
        "- 제목: {}".format(meta.get("subject", "")),
        "- 작성자: {}".format(meta.get("author", "")),
        "- 변경 파일: {}".format(", ".join("`{}`".format(f) for f in files) if files else "(없음)"),
        "",
        "# 정적 분석 리포트 (힌트. 오탐 가능, diff 로 직접 검증할 것)",
        static_report_md.strip() if static_report_md and static_report_md.strip() else "(없음)",
        "",
        "# Unified diff",
        "```diff",
        truncate_diff(diff_text or "", max_diff_chars).rstrip("\n"),
        "```",
    ]
    return "\n".join(lines)


def _default_http_post(url: str, headers: dict, payload: dict) -> dict:
    data = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(url, data=data, headers=headers, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=HTTP_TIMEOUT_SEC) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        body = ""
        try:
            body = e.read().decode("utf-8", "replace")[:500]
        except Exception:
            pass
        raise RuntimeError("HTTP {} from {}: {}".format(e.code, url, body)) from e


def _call_llm(provider: str, model: str, api_key: str, base_url: str,
              system: str, user: str, http_post: Callable) -> str:
    provider = (provider or "anthropic").lower()
    if provider == "anthropic":
        url = (base_url or ANTHROPIC_DEFAULT_URL).rstrip("/") + "/v1/messages"
        headers = {
            "x-api-key": api_key,
            "anthropic-version": ANTHROPIC_VERSION,
            "content-type": "application/json",
        }
        payload = {
            "model": model or ANTHROPIC_DEFAULT_MODEL,
            "max_tokens": ANTHROPIC_MAX_TOKENS,
            "system": system,
            "messages": [{"role": "user", "content": user}],
        }
        resp = http_post(url, headers, payload)
        blocks = resp.get("content") or []
        return "".join(b.get("text", "") for b in blocks if isinstance(b, dict) and b.get("type", "text") == "text")
    if provider == "openai":
        url = (base_url or OPENAI_DEFAULT_URL).rstrip("/") + "/chat/completions"
        headers = {
            "Authorization": "Bearer " + api_key,
            "content-type": "application/json",
        }
        payload = {
            "model": model or OPENAI_DEFAULT_MODEL,
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": user},
            ],
        }
        resp = http_post(url, headers, payload)
        return resp["choices"][0]["message"]["content"] or ""
    raise ValueError("unsupported provider: {}".format(provider))


def _normalize_markdown(text: str) -> str:
    """Strip a wrapping code fence / preamble; require the two section headings."""
    text = text.strip()
    m = re.match(r"^```(?:markdown|md)?[ \t]*\n(.*)\n```$", text, re.DOTALL)
    if m:
        text = m.group(1).strip()
    m1 = _SECTION1_RE.search(text)
    if not m1 or not _SECTION2_RE.search(text):
        raise ValueError("LLM output lacks required sections")
    return text[m1.start():].strip() + "\n"


def _fallback_markdown(static_report_md: str, meta: dict, reason: str) -> str:
    files = meta.get("changed_files") or []
    file_line = ", ".join("`{}`".format(f) for f in files) if files else "(확인된 변경 파일 없음)"
    static = static_report_md.strip() if static_report_md and static_report_md.strip() else "정적 분석 경고 없음"
    return "\n".join([
        SECTION1_HEADING,
        "- **변경 파일**: " + file_line,
        "- **핵심 변경 내용**:",
        "  - LLM 검토를 수행하지 못해 변경 내용 요약을 생략함 ({})".format(reason),
        "",
        "---",
        "",
        SECTION2_HEADING,
        "",
        "### 정적 분석 경고 (LLM 미검토)",
        "",
        static,
        "",
    ])


def review_commit(diff_text: str, static_report_md: str, meta: dict, *,
                  provider: str = "anthropic", model: str = "", api_key: str = "",
                  base_url: str = "", max_diff_chars: int = 120000,
                  http_post: Optional[Callable] = None, engine: str = "api",
                  repo_root: Optional[str] = None, cli_runner: Optional[Callable] = None) -> Dict[str, object]:
    """Review one commit with an LLM.

    meta keys: repo, branch, sha, subject, author, changed_files(list).
    Returns {'markdown': str, 'defect_count': int, 'security_count': int, 'llm_used': bool}.
    Never raises: without api_key or on any failure a static-report fallback is returned.
    """
    meta = meta or {}
    static_report_md = static_report_md or ""
    if engine == "api" and not api_key:
        return {
            "markdown": _fallback_markdown(static_report_md, meta, "API 키 없음"),
            "defect_count": 0, "security_count": 0, "llm_used": False,
        }
    try:
        user = _build_user_message(diff_text, static_report_md, meta, max_diff_chars)
        if engine == "api":
            text = _call_llm(provider, model, api_key, base_url, SYSTEM_PROMPT, user,
                             http_post or _default_http_post)
        else:
            text = call_cli(engine, model, SYSTEM_PROMPT, user, repo_root, cli_runner)
        md = _normalize_markdown(text)
    except Exception as e:  # noqa: BLE001 - contract: never raise
        reason = "LLM 호출 실패: {}".format(type(e).__name__)
        return {
            "markdown": _fallback_markdown(static_report_md, meta, reason),
            "defect_count": 0, "security_count": 0, "llm_used": False,
        }
    return {
        "markdown": md,
        "defect_count": len(_DEFECT_RE.findall(md)),
        "security_count": len(_SECURITY_RE.findall(md)),
        "llm_used": True,
    }
