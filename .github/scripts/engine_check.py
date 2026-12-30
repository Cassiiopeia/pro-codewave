"""Each engine on a tiny repository: mistake reported, correct twin quiet; a missing tool fails: engine_check.py [name ...]"""
import json
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT), str(ROOT / 'tests')]

from procodewave.analyzers.versions import load_catalog  # noqa: E402
from procodewave.engines import c_family  # noqa: E402
from test_core_pipeline import (BLOCKING_REPOSITORY, BLOCKING_SCREEN, CSHARP_SAMPLES,  # noqa: E402
                                FREEING_SOURCE)

# a review that says one of these left something unchecked
_UNCHECKED = re.compile(r'not (?:checked|traced|installed|found)|skipped|failed to|Analyzer `\w+` failed|Unknown analyzer',
                        re.IGNORECASE)
# optional project linters that no example is about
_EXPECTED_NOTES = ('eslint: executable `eslint` not found',)

_MANIFEST = '<manifest xmlns:android="http://schemas.android.com/apk/res/android" package="demo">\n</manifest>\n'


def _python():
    pyyaml = next(rule for rule in load_catalog() if rule['id'] == 'pyyaml.load-without-loader')['samples']
    files = dict(pyyaml['catches'])
    files['correct.py'] = 'import yaml\n\nconfig = yaml.safe_load(open("a.yml"))\n'
    files['shell.py'] = 'import subprocess\n\n\ndef run(command):\n    subprocess.run(command, shell=True)\n'
    files['shell_correct.py'] = 'import subprocess\n\n\ndef run(command):\n    subprocess.run([command])\n'
    files['name.py'] = 'def total(items):\n    return sum(items) + extra\n'
    files['name_correct.py'] = 'def total(items, extra):\n    return sum(items) + extra\n'
    return files, {('app.py', 3), ('shell.py', 5), ('name.py', 2)}, {'version-rules', 'bandit', 'ruff'}


def _kotlin():
    imports = 'import android.app.Activity\n\n'
    field = ' private val repository = Repository()\n'
    screen = imports + BLOCKING_SCREEN.replace(' override', field + ' override')
    files = {'app/src/main/AndroidManifest.xml': _MANIFEST,
             'app/src/main/java/demo/Repository.kt': BLOCKING_REPOSITORY,
             'app/src/main/java/demo/Main.kt': screen % 'repository.load()',
             'app/src/main/java/demo/Other.kt':
                 (screen % 'executor.execute { repository.load() }').replace('class Main', 'class Other')}
    return files, {('app/src/main/java/demo/Main.kt', 6)}, {'kotlin-android'}


def _c_cpp():
    include = '#include <stdlib.h>\n'
    files = {
        # cppcheck: inside one function
        'leak.c': include + 'void leak(void) {\n    char *p = malloc(10);\n    p[0] = 0;\n}\n',
        'leak_correct.c': include + 'void keep(void) {\n    char *p = malloc(10);\n    p[0] = 0;\n    free(p);\n}\n',
        # Joern: a pointer freed by another function
        'use.c': include + FREEING_SOURCE % '    drop(a);\n    a[0] = stop;\n',
        'use_correct.c': include + (FREEING_SOURCE % '    drop(a);\n    a = 0;\n    stop = 1;\n')
        .replace('drop', 'release').replace('void use', 'void reset'),
        '.pro-codewave.json': json.dumps({'analyzers': ['generic', {'c-cpp': {'cross_file': True}}]}),
    }
    return files, {('leak.c', 5), ('use.c', 7)}, {'c-cpp'}


def _csharp():
    expected = {(name, number) for name, text in CSHARP_SAMPLES.items()
                for number, line in enumerate(text.split('\n'), 1) if '// finds ' in line}
    return dict(CSHARP_SAMPLES), expected, {'csharp'}


def _javascript():
    files = {'package.json': '{"name": "demo", "version": "1.0.0"}\n',
             'auth.js': 'async function canDelete(user) {\n  return user.isAdmin;\n}\nmodule.exports = { canDelete };\n',
             'del.js': "const { canDelete } = require('./auth');\n\nasync function remove(user) {\n"
                       '  if (canDelete(user)) {\n    return 1;\n  }\n  return 0;\n}\n',
             'del_correct.js': "const { canDelete } = require('./auth');\n\nasync function removeChecked(user) {\n"
                               '  if (await canDelete(user)) {\n    return 1;\n  }\n  return 0;\n}\n'}
    return files, {('del.js', 4)}, {'javascript'}


REVIEWS = {'python': _python, 'kotlin': _kotlin, 'c-cpp': _c_cpp, 'csharp': _csharp, 'javascript': _javascript}


def _without_known_limits(report: str) -> str:
    """What the C/C++ parser never follows is written in every report: a limit, not a failure"""
    for limit in c_family.not_checked(ROOT / 'no-such-folder'):
        report = report.replace(limit, '')
    return report


def _commit(folder: Path, files: dict) -> None:
    def git(*arguments):
        subprocess.run(['git', '-C', str(folder), '-c', 'user.name=ci', '-c', 'user.email=ci@example.com', *arguments],
                       check=True, capture_output=True)

    git('init', '-q')
    git('commit', '-qm', 'empty', '--allow-empty')
    for name, text in files.items():
        (folder / name).parent.mkdir(parents=True, exist_ok=True)
        (folder / name).write_text(text, encoding='utf-8')
    git('add', '-A')
    git('commit', '-qm', 'sample')


def _review(folder: Path, output_format: str) -> str:
    # trusted: the sample's own config turns the cross-file C rules on
    done = subprocess.run([sys.executable, str(ROOT / 'procodewave' / 'launch.py'), 'review', '--repo-path', str(folder),
                           '--base', 'HEAD~1', '--trust-repo-config', '--format', output_format], capture_output=True, text=True,
                          encoding='utf-8', errors='replace', env={**os.environ, 'PROCODEWAVE_LANG': 'en'})
    if done.returncode:
        raise AssertionError(f'review ended with {done.returncode}: {done.stderr[-2000:]}')
    return done.stdout


def check_review(language: str) -> None:
    files, expected, analyzers = REVIEWS[language]()
    with tempfile.TemporaryDirectory(prefix='engine-check-') as temporary:
        folder = Path(temporary)
        _commit(folder, files)
        result = json.loads(_review(folder, 'json'))
        report = _review(folder, 'md')  # the Markdown also holds what each analyzer could not trace
    found = {(f['file'], f['line']) for f in result['findings']}
    ran = {f['analyzer'] for f in result['findings']}
    if found != expected or not analyzers <= ran:
        raise AssertionError(f'expected {sorted(expected)} from {sorted(analyzers)}, got {sorted(found)} from '
                             f'{sorted(ran)}\nnotes of that run: {result["notes"]}\n{report}')
    unchecked = [line for line in _without_known_limits(report).split('\n') + result['notes']
                 if _UNCHECKED.search(line) and not any(note in line for note in _EXPECTED_NOTES)
                 and '<summary>' not in line]
    if unchecked:
        raise AssertionError('something was not checked:\n' + '\n'.join(unchecked))


def check_dart() -> None:
    """Dart has no review rules yet: one call across files is traced"""
    from procodewave.engines.dart import build_call_graph

    with tempfile.TemporaryDirectory(prefix='engine-check-') as temporary:
        folder = Path(temporary)
        _commit(folder, {'pubspec.yaml': 'name: demo\nenvironment:\n  sdk: ^3.0.0\n',
                         'lib/helper.dart': 'void helper() {}\n\nvoid idle() {}\n',
                         'lib/run.dart': "import 'helper.dart';\n\nvoid run() {\n  helper();\n}\n"})
        graph = build_call_graph(folder)
    if graph.not_checked:
        raise AssertionError('not checked: ' + '; '.join(graph.not_checked))
    calls = {(graph.functions[c.caller].name, graph.functions[c.callee].name, c.certainty) for c in graph.calls}
    names = {(caller.split('(')[0], callee.split('(')[0], certainty) for caller, callee, certainty in calls}
    if names != {('run', 'helper', 'certain')}:
        raise AssertionError(f'expected run > helper only, got {sorted(names)}')


def main(argv) -> int:
    results = {}
    for name in argv or [*REVIEWS, 'dart']:
        print(f'::group::{name}', flush=True)
        try:
            check_dart() if name == 'dart' else check_review(name)
            results[name] = 'pass'
        except Exception as error:  # noqa: BLE001 - every language is reported, one does not hide the others
            results[name] = 'FAIL'
            print(f'{type(error).__name__}: {error}')
        print('::endgroup::', flush=True)
        print(f'{name}: {results[name]}', flush=True)
    summary = os.environ.get('GITHUB_STEP_SUMMARY')
    if summary:
        with open(summary, 'a', encoding='utf-8') as handle:
            handle.write(f"| Engine | {os.environ.get('RUNNER_OS', '')} |\n|---|---|\n"
                         + ''.join(f'| {name} | {result} |\n' for name, result in results.items()))
    return 0 if set(results.values()) == {'pass'} else 1


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
