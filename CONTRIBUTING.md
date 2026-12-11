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

## 분석기 추가
1. `procodewave/analyzers/<name>.py` 한 파일에 `Analyzer` 인터페이스(`procodewave/core/`)를 구현하고 `Finding` 을 반환한다.
2. 외부 도구는 미설치 시 건너뛰도록 한다.
3. `tests/` 에 테스트를 추가하고 `config.example.yml` 에 옵션을 문서화한다.
4. 서드파티 패키지는 `entry_points["procodewave.analyzers"]` 로 등록할 수 있다.
