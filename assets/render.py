"""README·랜딩 페이지 이미지를 실제 CLI 출력으로 만든다.

    python assets/render.py            # Chrome 경로는 CHROME 환경 변수로 지정 가능
필요: Pillow, Chrome 또는 Chromium. 예제 저장소는 임시 폴더에 만든다.
"""
import html
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

from PIL import Image

OUT = Path(__file__).resolve().parent
ROOT = OUT.parent
COMMAND = 'npx github:Cassiiopeia/pro-codewave review --working'
ANSI = {'1': 'font-weight:700', '2': 'opacity:.65', '90': 'color:#8b93a7', '31': 'color:#ff6b6b',
        '33': 'color:#f5c451', '34': 'color:#6ea8ff', '35': 'color:#d58cff', '36': 'color:#58d6c9',
        '1;31': 'color:#ff6b6b;font-weight:700', '1;35': 'color:#d58cff;font-weight:700'}
TEXT = {
    'en': {'tag': 'See how far a one-line change spreads,<br>before you commit.',
           'sub': 'Risky patterns · missed sibling changes · SQL → Java → UI impact paths',
           'chips': ['CLI', 'GitHub Action', 'Agent skill', 'No server, no API key'],
           'impact': 'One changed SQL line, traced to the screen',
           'steps': ['Changed SQL', 'DAO method', 'Controller', 'Screen']},
    'ko': {'tag': '고친 한 줄이 어디까지 번지는지,<br>커밋하기 전에 알려 줍니다.',
           'sub': '위험 패턴 · 빠뜨린 형제 코드 · SQL → Java → 화면 영향 경로',
           'chips': ['CLI', 'GitHub Action', '에이전트 스킬', '서버·API 키 불필요'],
           'impact': '바꾼 SQL 한 줄을 화면까지 추적',
           'steps': ['바뀐 SQL', 'DAO 메서드', 'Controller', '화면']},
}
DEMO = {
    'pom.xml': '<project/>\n',
    'src/main/java/demo/shop/OrderController.java': '''package demo.shop;

@Controller
public class OrderController {
    private final OrderDao orderDao;

    @RequestMapping("/order/list.do")
    public String list(HttpServletRequest request, Model model) {
        model.addAttribute("orders", orderDao.selectOrders(request.getParameter("sort")));
        return "order/list";
    }
}
''',
    'src/main/java/demo/shop/OrderDao.java': '''package demo.shop;

public class OrderDao {
    private SqlSession sqlSession;

    public List<Order> selectOrders(String sort) {
        return sqlSession.selectList("demo.shop.OrderMapper.selectOrders", sort);
    }
}
''',
    'src/main/resources/mapper/OrderMapper.xml': '''<?xml version="1.0" encoding="UTF-8"?>
<mapper namespace="demo.shop.OrderMapper">
  <select id="selectOrders" resultType="Order">
    SELECT ID, AMOUNT FROM TB_ORDER
    ORDER BY ID
  </select>
</mapper>
''',
    'src/main/webapp/WEB-INF/jsp/list.jsp': '<a href="/order/list.do">orders</a>\n',
}


def run(args, cwd, env):
    return subprocess.run(args, cwd=cwd, env=env, check=True, capture_output=True, text=True, encoding='utf-8')


def demo_outputs(work: Path, lang: str):
    repo = work / lang / 'shop'
    for name, body in DEMO.items():
        path = repo / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(body, encoding='utf-8')
    env = dict(os.environ, PYTHONPATH=str(ROOT), PYTHONUTF8='1', PROCODEWAVE_HOME=str(work / 'home'), PROCODEWAVE_LANG=lang)
    run(['git', 'init', '-q'], repo, env)
    run(['git', 'add', '-A'], repo, env)
    run(['git', '-c', 'user.name=demo', '-c', 'user.email=demo@example.com', 'commit', '-qm', 'init'], repo, env)
    mapper = repo / 'src/main/resources/mapper/OrderMapper.xml'
    mapper.write_text(mapper.read_text(encoding='utf-8').replace('ORDER BY ID', 'ORDER BY ${sort}'), encoding='utf-8')
    code = ('from procodewave.core.pipeline import run_review; from pathlib import Path; '
            'r = run_review(Path("."), None, working=True); print(r.to_terminal(True)); print("@@@"); print(r.report_md)')
    terminal, markdown = run([sys.executable, '-c', code], repo, env).stdout.split('@@@')
    cli = [sys.executable, '-m', 'procodewave', 'config']
    session = []
    for args in (['set', 'fail_on', 'high'], ['set', 'exclude', '**/generated/**'], ['get', 'fail_on']):
        output = run(cli + args, repo, env).stdout.strip()
        output = output.replace(str(repo.resolve()) + os.sep, '').replace(str(repo) + os.sep, '')
        session += [f'$ pro-codewave config {" ".join(args)}', output]
    return terminal.strip('\n'), markdown, '\n'.join(session)


def ansi_html(text: str) -> str:
    out, is_open = [], False
    for part in re.split(r'(\x1b\[[0-9;]*m)', text):
        code = re.fullmatch(r'\x1b\[([0-9;]*)m', part)
        if not code:
            out.append(html.escape(part))
            continue
        if is_open:
            out.append('</span>')
        is_open = code.group(1) not in ('', '0')
        if is_open:
            out.append(f'<span style="{ANSI.get(code.group(1), "")}">')
    return ''.join(out) + ('</span>' if is_open else '')


def page(body: str) -> str:
    return f'''<!doctype html><meta charset="utf-8"><style>
*{{box-sizing:border-box;margin:0}}
body{{background:#0b1020;color:#e6e9f2;font-family:"Segoe UI","Malgun Gothic",sans-serif;padding:36px;overflow:hidden}}
.term{{background:#131a2e;border:1px solid #27314f;border-radius:14px;overflow:hidden}}
.bar{{display:flex;gap:8px;padding:12px 16px;background:#1a2340}}
.bar i{{width:11px;height:11px;border-radius:50%;background:#3a466b}}
pre{{padding:18px 22px;font:16px/1.55 "Cascadia Mono",Consolas,"Malgun Gothic",monospace;white-space:pre-wrap}}
.prompt{{color:#58d6c9}}
</style>{body}'''


def terminal_html(content: str) -> str:
    return f'<div class="term"><div class="bar"><i></i><i></i><i></i></div><pre>{content}</pre></div>'


def command_line(text: str) -> str:
    return f'<span class="prompt">$</span> {html.escape(text)}\n'


def shoot(chrome: str, work: Path, name: str, body: str, width: int, height: int) -> Image.Image:
    source, target = work / f'{name}.html', work / f'{name}.png'
    source.write_text(page(body), encoding='utf-8')
    subprocess.run([chrome, '--headless', '--disable-gpu', '--hide-scrollbars', '--force-device-scale-factor=1',
                    f'--user-data-dir={work / "chrome"}', f'--window-size={width},{height}',
                    f'--screenshot={target}', source.as_uri()], check=True, capture_output=True)
    return Image.open(target).convert('RGB')


def main():
    chrome = os.environ.get('CHROME') or shutil.which('chrome') or shutil.which('chromium') \
        or shutil.which('google-chrome') or r'C:\Program Files\Google\Chrome\Application\chrome.exe'
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as temp:
        work = Path(temp)
        outputs = {lang: demo_outputs(work, lang) for lang in TEXT}
        fulls = {lang: command_line(COMMAND) + ansi_html(outputs[lang][0]) for lang in TEXT}

        for lang, t in TEXT.items():
            full = fulls[lang]
            chips = ''.join(f'<span style="border:1px solid #3a466b;border-radius:99px;padding:6px 14px">{c}</span>'
                            for c in t['chips'])
            hero = f'''<div style="display:flex;gap:40px;align-items:center;height:568px">
<div style="flex:0 0 500px"><div style="font-size:54px;font-weight:800">🌊 ProCodeWave</div>
<div style="font-size:28px;line-height:1.4;margin:22px 0 14px">{t['tag']}</div>
<div style="color:#9aa4c0;font-size:17px;margin-bottom:26px">{t['sub']}</div>
<div style="display:flex;flex-wrap:wrap;gap:10px;font-size:15px">{chips}</div></div>
<div style="flex:1">{terminal_html(full)}</div></div>'''
            shoot(chrome, work, f'hero-{lang}', hero, 1280, 640).save(OUT / f'hero.{lang}.png', optimize=True)

        _save_impact(chrome, work, outputs['en'][1])

        for lang in TEXT:
            suffix = '' if lang == 'en' else f'.{lang}'
            full, session = fulls[lang], outputs[lang][2]
            lines = full.split('\n')
            frames, durations = [], []
            for length in range(0, len(COMMAND) + 1, 4):
                body = terminal_html(command_line(COMMAND[:length]))
                frames.append(shoot(chrome, work, 'frame', body, 900, 460))
                durations.append(70)
            for count in (4, len(lines)):
                frames.append(shoot(chrome, work, 'frame', terminal_html('\n'.join(lines[:count])), 900, 460))
                durations.append(700 if count < len(lines) else 4000)
            # 정지 화면으로 보여도 결과가 보이도록 완성 장면을 맨 앞에 둠
            frames.insert(0, frames[-1])
            durations.insert(0, 1500)
            frames[0].save(OUT / f'demo{suffix}.gif', save_all=True, append_images=frames[1:], duration=durations,
                           loop=0, optimize=True)

            config = '\n'.join(command_line(line[2:]).rstrip() if line.startswith('$ ') else html.escape(line)
                               for line in session.split('\n'))
            shoot(chrome, work, 'config', terminal_html(config), 900, 330).save(OUT / f'config{suffix}.png', optimize=True)


def _save_impact(chrome: str, work: Path, markdown: str):
    """리포트의 영향 경로를 그림으로. 리포트에 없는 항목이 있으면 실패한다."""
    nodes = ['OrderMapper.xml', 'OrderDao.java', 'OrderController.java', 'list.jsp']
    details = ['selectOrders<br>ORDER BY ${sort}', 'selectOrders()', 'list() · line 9', 'order/list']
    missing = [n for n in nodes if n not in markdown]
    if missing:
        raise SystemExit(f'리포트에서 영향 경로를 찾지 못함: {missing}')
    for lang, t in TEXT.items():
        cards = []
        for step, name, detail in zip(t['steps'], nodes, details):
            cards.append(f'''<div style="flex:1;background:#131a2e;border:1px solid #27314f;border-radius:14px;padding:18px">
<div style="color:#58d6c9;font-size:14px">{step}</div><div style="font-weight:700;margin:8px 0;font-size:17px">{name}</div>
<div style="color:#9aa4c0;font:14px/1.5 Consolas,monospace">{detail}</div></div>''')
        arrow = '<div style="align-self:center;font-size:26px;color:#6ea8ff">→</div>'
        body = f'''<div style="font-size:24px;font-weight:700;margin-bottom:22px">{t['impact']}</div>
<div style="display:flex;gap:12px">{arrow.join(cards)}</div>'''
        shoot(chrome, work, f'impact-{lang}', body, 1100, 250).save(OUT / f'impact.{lang}.png', optimize=True)


if __name__ == '__main__':
    main()
