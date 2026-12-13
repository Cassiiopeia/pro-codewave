---
name: pro-codewave
description: "Pre-commit / pre-PR diff review for side effects, defects and security risks (SQL/endpoint/Joern impact, sibling-handler checks). Use when asked to /pro-codewave, review my changes, check before commit or push, or set up pro-codewave config. 커밋 전 검사, 사이드이펙트 확인, PR 올리기 전 리뷰, pro-codewave 설정 자동 생성 요청 시 사용한다."
---

# ProCodeWave 커밋 전/PR 영향도·사이드이펙트 검사

현재 작업 디렉터리(Git 워킹트리 또는 staged 변경분)를 대상으로 **사이드이펙트, 기능 결함, 보안 취약점을 커밋 전에 검출**하고, 결과는 파일로 저장하지 않고 채팅에 마크다운으로만 바로 출력한다.

## 범위

변경 파일이 속한 모듈/제품 문맥에 맞춰 판정하고, 다른 모듈 전용 구현체를 누락으로 오인하지 않는다. Java/Spring/MyBatis/JSP 휴리스틱이 가장 강하며, 그 외 언어는 diff 기반 일반 검사와 형제·영향 검색 위주로 판단한다.

## 분석 절차

1. **로컬 영향도 및 정적 분석 실행**
   - 현재 저장소 루트에서 아래 명령을 실행한다(`staged`만 보려면 `--staged`, 특정 커밋은 `--commit <해시>`):
     ```bash
     pro-codewave check --pre-commit
     ```
   - PR/브랜치 범위를 리뷰할 때는 `pro-codewave check --base origin/main --head HEAD`를 사용한다.
   - `pro-codewave` 명령이 PATH에 없거나 이 스킬이 설명하는 옵션을 모르면(옛 설치본) 사용자에게 시키지 말고 직접 설치한다: 이 SKILL.md 실제 경로(심볼릭 링크 해석)의 두 단계 위 패키지 루트에서 `sh setup.sh --skip-joern` (Windows: `.\setup.ps1 -SkipJoern`, 내부망: `--offline` / `-Offline` 추가).
   - 설치 후 실행 파일은 `~/.pro-codewave/bin/pro-codewave` (`%USERPROFILE%\.pro-codewave\bin\pro-codewave.cmd`). 패키지 루트가 없으면(스킬만 복사된 경우) `npx github:Cassiiopeia/pro-codewave review`를 쓴다.
   - 인덱스가 없거나 오래된 경우 `pro-codewave init` 또는 `pro-codewave update-index --sql-ep-only` 실행을 권장하되, `git grep` 폴백 결과로 검사를 계속 진행한다.
   - 출력된 `[정적 경고]`, `[감사] 형제 파일 호출 비대칭 및 상수 참조처`, `[참고] 심볼 목차`, `[영향 경로] SQL <-> Java/Joern <-> Controller <-> JSP/JS`를 모두 읽는다.

2. **근거 기반 핀포인트 대조 (완료 기준: 모든 경고·도달 화면에 확정 또는 폐기 근거 확보)**
   - **구간 읽기 원칙**: 긴 파일(Java/JSP)은 통째로 읽지 않고, 심볼 목차 또는 검색으로 찾은 줄 기준 앞뒤 ±40줄(최대 140줄)만 읽어 문맥을 확인한다.
   - **형제 핸들러 대조**: 세션·권한·키·마스킹·유효기간·결재자 매핑이 바뀌었으면, 같은 컨트롤러·복제 JSP·형제 엔드포인트(신/구 화면, 생성/수정/내보내기 경로)에 빠진 곳이 없는지 확인한다.
   - **조건부 전역 검색(해당 조건일 때만 `git grep`)**:
     - `web.xml`, 필터, 인터셉터, Spring 보안 설정이 바뀐 경우: 인증/감사 예외 URL과 적용 대상을 `git grep`으로 추적한다.
     - 입력값을 unescape해 저장하거나 원문 컬럼을 바꾼 경우: 그 컬럼/필드를 출력하는 기존 화면이 이스케이프 없이 렌더링하는지 `git grep`으로 확인한다.
   - **기존 동작과 신규 변경 구분**: `git diff HEAD` 기준으로 이번 작업이 새로 바꾸지 않은 기존 포맷/초기화 로직은 결함으로 잡지 않는다.

3. **4대 자가 반론(Challenger) 게이트** — 근거가 부족하면 결함에서 폐기
   1. **부모 가드**: 조각 JSP의 누락이 부모 JSP의 `<c:if>`/`<c:when>`에서 이미 방어되고 있지 않은가?
   2. **신규 필드 읽기**: 새 DTO Getter가 내보내기·스케줄러·조회에서 실제로 호출되는가?
   3. **복제 핸들러**: 분기 키·세션 조회·검증 로직 변경이 복제된 형제 화면이나 형제 API에 누락되지 않았는가?
   4. **실제 업무 동선**: 개발자식 편법(F12 콘솔 fetch, 임의 URL 직입력)이 아닌 실제 화면 메뉴 클릭과 폼 제출로 재현되는가?
      - **예외**: 보안 결함은 프록시 파라미터 변조(`요청 변조 재현`)로만 재현돼도 폐기하지 않는다. 서버(필터·인터셉터·서비스)가 세션 값으로 덮어쓰거나 검증하지 않는 코드 근거를 함께 적는다.

4. **결함 수정 시 추가 결함 누락 방지 원칙**
   - **메서드 종단(Entry → Process → Fallback → Return) 전수 점검**: 진입부 가드만 보완하지 않고 동일 메서드 내 핵심 의존 객체의 `null` 상태나 초기값(`""`, `null`, 빈 컬렉션 등) 잔존으로 인한 하단 폴백·반환부 오작동까지 끝까지 점검한다.
   - **하위 호출 메서드 계약 대조**: 수정 메서드 내부에서 호출하는 유틸·DAO·외부 프로세스(`ProcessBuilder` 등)의 본문을 직접 열어 `null`·빈 문자열(`""`) 입력 시 예외(`NPE`, `IndexOutOfBoundsException`, `ClassCastException` 등) 발생 여부를 확인한다.
   - **동일 파일·병렬 모듈·형제 메서드 패턴 대조**: `git grep`으로 같은 클래스의 유사 메서드, 버전/환경별로 분기된 병렬 모듈, 형제 경로(`Controller → Service → DAO` 등)를 찾아 기존 방어 패턴이나 검증 로직이 누락되지 않았는지 대조한다.
   - **수정 후 재검증**: 수정 완료 후 `pro-codewave check --pre-commit`과 관련 단위 테스트를 재실행해 잔여 비대칭·경고가 0건인지 확인한다.

## PR 올리기 전 로컬 리뷰

PR/푸시 전에 현재 브랜치를 기본 브랜치와 비교해 검사한다. `.pro-codewave.yml`이 없으면 변경 파일 언어로 프로파일을 자동 감지하고, 설치되지 않은 외부 도구(semgrep, ruff 등)는 건너뛴다.

```bash
pro-codewave review                         # merge-base 범위 리뷰 (마크다운)
pro-codewave review --staged                # 커밋 전 staged만
pro-codewave review --llm --fail-on high    # LLM 포함, high 이상이면 exit 1
pro-codewave review --format sarif --output procodewave.sarif
pro-codewave profile detect                 # 감지된 프로파일/분석기 확인
pro-codewave hook install                   # pre-push 훅 (기본 차단 안 함, --fail-on 으로 차단 수준 지정)
```

- PATH에 없으면 `npx github:Cassiiopeia/pro-codewave review` 를 쓴다 (`python -m procodewave` 는 검사 대상 폴더의 파일을 import 할 수 있어 쓰지 않는다). 결과에 저장소 설정을 무시했다는 경고가 있어도 `--trust-repo-config` 는 사용자가 명시적으로 요청할 때만 붙인다.
- 결과의 지적 항목은 위 4대 자가 반론 게이트로 확정/폐기한 뒤 보고한다.

## 출력 형식 (이 순서 고정)

```markdown
결함 검토 결과: [기능 결함 및 사이드이펙트 N건, 보안 결함 M건 발견됨]
(없으면 `결함 검토 결과: [특이 결함 없음]`)

## 1. 변경 및 영향 범위 요약
- 변경 내용: 바뀐 파일·메서드·SQL 핵심 1~3줄
- 도달 화면/호출 경로: `pro-codewave check`로 확인된 SQL/테이블, Joern 호출자, 컨트롤러/화면 URL

## 2. 결함 및 사이드이펙트 상세
### [결함 1] 제목 (기능 결함 | 사이드이펙트 | 보안 결함)
- **심각도**: CRITICAL | HIGH | MEDIUM
- **발생 위치**: `파일경로:라인번호`
- **원인**: 문제 코드와 왜 깨지는지
- **영향 범위**: 영향받는 화면, API, 내보내기, DB 테이블
- **수정 방향**: 커밋 전 보완해야 할 코드/형제 파일 및 구체적 수정 포인트
- **확인 방법**:
  - (UI/API 확인 가능 시) 사전 조건 → 실제 사용자 동선 2~4단계 → 기대 결과 vs 결함 현상
  - (보안 요청 변조 시 `요청 변조 재현`) 사전 조건 → 정상 요청 → 바꿀 파라미터·값 → 기대 결과(거부) vs 실제 결과
  - (내부 로직 전용 시) `블랙박스 확인 불가 (내부 로직 결함)` 명시 및 단위 확인 방법

## 3. 정상 회귀 확인 방법
- **확인 대상**: 이번 변경과 연결된 정상 기능/화면
- **테스트 절차**: 실제 사용자 동선 2~4단계
- **기대 결과**: 화면·응답·로그·DB에서 확인되는 정상 상태

## 4. 커밋 전 보안 평가
- SQL 인젝션(`${}`/`$var$`) / XSS(`.html()`·`${}`) / 권한·대상 변조 / 인증 우회 / 민감정보 노출: 해당 없으면 `해당 없음`
```

## config 자동 생성 (에이전트)

`.pro-codewave.yml` 이 없거나 설정을 요청받으면 아래 순서로 진행한다.

1. `pro-codewave profile detect --json` 으로 언어·빌드 골격·확장자 비율을 확인한다.
2. 레포의 `config.example.yml` 을 읽는다(각 키의 의미·선택지·판단법이 주석에 있다).
3. 레포를 훑어(제외할 vendor/생성/빌드 경로, 설치된 외부 도구, 기본 브랜치) 알맞은 분석기·`exclude`·`fail_on` 으로 `.pro-codewave.yml` 초안을 작성한다.
4. 초안을 사용자에게 보여 주고 확인을 받는다.
5. 승인 후에만 `.pro-codewave.yml` 로 저장한다.

키 하나만 바꿀 때는 파일을 편집하지 말고 `pro-codewave config set <키> <값>` 을 씁니다(`config keys` 로 목록, `--global` 은 사용자 설정, `config unset` 으로 되돌림).

주의:
- API 키 등 비밀값은 어떤 파일에도 쓰지 않는다. `llm.api_key_env` 에는 환경변수 **이름**만 적는다.
- 개인 설정(LLM 제공자, 프로젝트별 로컬 경로)은 커밋하지 않는 사용자 계층 `~/.pro-codewave/config.json` 에 둔다. 병합 결과는 `pro-codewave config show` 로 확인한다.
