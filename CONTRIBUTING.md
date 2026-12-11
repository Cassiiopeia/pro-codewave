# Contributing

## 개발 환경
```bash
python -m pip install -e ".[yaml]"
```
Python 3.9+ / Node 18+ (npm 래퍼 확인용).

## 테스트
```bash
python -m unittest discover -s tests
node bin/pro-codewave.js doctor
```

## 커밋 스타일
Conventional Commits (`feat:`, `fix:`, `docs:`, `refactor:`, `test:`, `chore:`). 본문은 한국어 가능.

## 언어 추가
1. `procodewave/core/languages.json` 에 프로파일 한 항목 (확장자, 빌드 파일, 분석기, 코드블록 언어)
2. 언어 전용 위험 패턴은 `procodewave/analyzers/generic_rules.json` 에 규칙 추가
3. 외부 도구(린터)가 있으면 `procodewave/analyzers/presets.py` 에 SARIF/정규식 설정 추가
4. `tests/test_languages.py` 에 예시 추가

## 분석기 추가
1. `procodewave/analyzers/<name>.py` 한 파일에 `Analyzer` 인터페이스(`procodewave/core/`)를 구현하고 `Finding` 을 반환한다.
2. 외부 도구는 미설치 시 건너뛰도록 한다.
3. `tests/` 에 테스트를 추가하고 `config.example.yml` 에 옵션을 문서화한다.
4. 서드파티 패키지는 `entry_points["procodewave.analyzers"]` 로 등록할 수 있다.
