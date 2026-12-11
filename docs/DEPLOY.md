# 배포

## 흐름
```
git tag v1.2.3 && git push origin v1.2.3
  -> .github/workflows/release.yml
     1. 테스트
     2. sdist/wheel 빌드 (python -m build)
     3. GitHub Release 생성(자동 노트, dist/* 첨부)
     4. 플로팅 메이저 태그 v1 을 v1.2.3 으로 강제 이동
     5. (선택) npm publish  — 시크릿 NPM_TOKEN 이 있을 때만
     6. (선택) PyPI upload  — 시크릿 PYPI_TOKEN 이 있을 때만
```
`workflow_dispatch` 로 수동 실행도 가능하다. 릴리스 전 `package.json`/`pyproject.toml` 의 version 을 올리고 `CHANGELOG.md` 를 정리한다.

## 소비자 사용법
- GitHub Action 고정: `uses: Cassiiopeia/diffguard@v1` (재사용 워크플로: `.../.github/workflows/review.yml@v1`). 완전 고정은 `@v1.2.3`.
- 에이전트 스킬: `npx skills add Cassiiopeia/diffguard`
- 설치 없이 실행: `npx github:Cassiiopeia/diffguard review` (npm 게시 후 `npx diffguard review`)
- pip: `pip install "diffguard[yaml]"` (PyPI 게시 시) 또는 `pip install git+https://github.com/Cassiiopeia/diffguard@v1`
