"""랜딩 페이지 생성: python site/build.py [출력 폴더, 기본 _site]"""
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
REPO = 'https://github.com/Cassiiopeia/pro-codewave'
INSTALL = [
    'npx github:Cassiiopeia/pro-codewave review --working',
    'npx skills add Cassiiopeia/pro-codewave',
    'pro-codewave config set fail_on high',
]
PAGES = {
    'en': dict(
        file='index.html', other=('ko.html', '한국어'), title='ProCodeWave: review a git diff before you commit',
        tag='See how far a one-line change spreads, before you commit.',
        lead='ProCodeWave reads your git diff and finds risky patterns, missed sibling changes and SQL → Java → UI impact paths. No server, no API key.',
        what='What it does', install='Install', steps=['Run without installing (Node.js 18+, Python 3.9+)', 'Or add the agent skill', 'Change options with commands'],
        features='Features', cards=[
            ('Risk patterns', 'SQL injection, XSS, leaked secrets, shell execution, disabled TLS verification.'),
            ('Impact paths', 'From a changed SQL statement to DAO, controller and screen (Java web).'),
            ('Sibling checks', 'Spots handlers that probably needed the same change.'),
            ('Where you work', 'CLI, pre-push hook, GitHub Action and agent skill share one engine.'),
            ('Your tools too', 'Runs ruff, bandit, eslint, gosec, clippy and semgrep when installed.'),
            ('Honest limits', 'Heuristics with false positives and misses. Accuracy is published in the README.')],
        demo='Demo', note='Output is English by default; `pro-codewave config set lang ko --global` switches to Korean.', docs='Read the docs', github='GitHub', start='Get started'),
    'ko': dict(
        file='ko.html', other=('index.html', 'English'), title='ProCodeWave: 커밋 전 git diff 검사',
        tag='고친 한 줄이 어디까지 번지는지, 커밋하기 전에 알려 줍니다.',
        lead='ProCodeWave 는 git diff 를 읽어 위험 패턴, 빠뜨린 형제 코드, SQL → Java → 화면 영향 경로를 찾습니다. 서버도 API 키도 필요 없습니다.',
        what='하는 일', install='설치', steps=['설치 없이 실행 (Node.js 18+, Python 3.9+)', '에이전트 스킬로 추가', '옵션은 명령으로 변경'],
        features='주요 기능', cards=[
            ('위험 패턴', 'SQL 주입, XSS, 비밀키 노출, 셸 실행, TLS 검증 해제.'),
            ('영향 경로', '바뀐 SQL 에서 DAO, Controller, 화면까지 추적 (Java 웹).'),
            ('형제 검사', '같은 변경이 필요했을 핸들러를 알려 줍니다.'),
            ('일하는 곳 어디서나', 'CLI, pre-push 훅, GitHub Action, 에이전트 스킬이 같은 엔진을 씁니다.'),
            ('기존 도구 연동', 'ruff · bandit · eslint · gosec · clippy · semgrep 을 설치돼 있으면 실행.'),
            ('한계도 공개', '휴리스틱이라 오탐·누락이 있습니다. 정확도는 README 에 공개합니다.')],
        demo='데모', note='', docs='문서 보기', github='GitHub', start='시작하기'),
}
CSS = '''*{box-sizing:border-box;margin:0;padding:0}
body{background:#0b1020;color:#e6e9f2;font:16px/1.65 system-ui,"Segoe UI","Malgun Gothic",sans-serif}
a{color:#6ea8ff;text-decoration:none}
.wrap{max-width:1040px;margin:0 auto;padding:0 22px}
nav{display:flex;justify-content:space-between;align-items:center;padding:18px 0;gap:12px}
nav b{font-size:19px}nav span{display:flex;gap:18px}
header{text-align:center;padding:48px 0 28px}
h1{font-size:clamp(28px,5vw,46px);line-height:1.25;margin-bottom:16px}
header p{color:#9aa4c0;max-width:680px;margin:0 auto 26px}
.btn{display:inline-block;border:1px solid #3a466b;border-radius:10px;padding:10px 20px;margin:4px}
.btn.main{background:#2f6bdc;border-color:#2f6bdc;color:#fff}
img{max-width:100%;height:auto;border-radius:14px;display:block;margin:0 auto}
section{padding:44px 0}h2{font-size:28px;margin-bottom:22px}
.grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(280px,1fr));gap:14px}
.card{background:#131a2e;border:1px solid #27314f;border-radius:14px;padding:20px;min-width:0}
.card p{color:#9aa4c0}
.step{margin-bottom:16px}
pre{background:#131a2e;border:1px solid #27314f;border-radius:10px;padding:14px 16px;overflow-x:auto;font:14px/1.6 "Cascadia Mono",Consolas,monospace}
.demo img{margin-bottom:18px}
footer{border-top:1px solid #27314f;padding:26px 0;color:#9aa4c0;text-align:center}'''


def render(lang: str, t: dict) -> str:
    cards = ''.join(f'<div class="card"><h3>{a}</h3><p>{b}</p></div>' for a, b in t['cards'])
    steps = ''.join(f'<div class="step"><p>{a}</p><pre><code>{b}</code></pre></div>' for a, b in zip(t['steps'], INSTALL))
    note = f'<p>{t["note"]}</p>' if t['note'] else ''
    href, label = t['other']
    readme = f'{REPO}{"/blob/main/README.ko.md" if lang == "ko" else "#readme"}'
    return f'''<!doctype html>
<html lang="{lang}">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>{t['title']}</title>
<meta name="description" content="{t['lead']}">
<meta property="og:title" content="{t['title']}">
<meta property="og:image" content="https://cassiiopeia.github.io/pro-codewave/assets/hero.{lang}.png">
<style>{CSS}</style>
</head>
<body>
<div class="wrap">
<nav><b>🌊 ProCodeWave</b><span><a href="#install">{t['install']}</a><a href="{REPO}">{t['github']}</a><a href="{href}">{label}</a></span></nav>
<header>
<h1>{t['tag']}</h1>
<p>{t['lead']}</p>
<a class="btn main" href="#install">{t['start']}</a><a class="btn" href="{readme}">{t['docs']}</a>
</header>
<img src="assets/demo.gif" alt="review" width="900" height="460">
<section><h2>{t['what']}</h2><img src="assets/impact.{lang}.png" alt="SQL → DAO → Controller → JSP" width="1100" height="250"></section>
<section id="install"><h2>{t['install']}</h2>{steps}</section>
<section><h2>{t['features']}</h2><div class="grid">{cards}</div></section>
<section class="demo"><h2>{t['demo']}</h2>
<img src="assets/config.png" alt="config set" width="900" height="330">{note}</section>
<footer>MIT License · <a href="{REPO}">{t['github']}</a></footer>
</div>
</body>
</html>
'''


def build(out: Path) -> None:
    shutil.rmtree(out, ignore_errors=True)
    (out / 'assets').mkdir(parents=True)
    for image in list((ROOT / 'assets').glob('*.png')) + list((ROOT / 'assets').glob('*.gif')):
        shutil.copy(image, out / 'assets')
    for lang, text in PAGES.items():
        (out / text['file']).write_text(render(lang, text), encoding='utf-8')


if __name__ == '__main__':
    build(Path(sys.argv[1] if len(sys.argv) > 1 else '_site').resolve())
