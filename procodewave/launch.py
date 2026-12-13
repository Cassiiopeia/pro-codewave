"""검사 대상 저장소(현재 폴더)의 파일을 import 하지 않고 실행한다.

    python <path>/procodewave/launch.py [--module=NAME] args...
`python -m` 은 현재 폴더를 import 경로 맨 앞에 두므로 검사 대상 저장소의 코드가 실행될 수 있다.
"""
import os
import sys


def main() -> None:
    package_root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    current = os.path.normcase(os.getcwd())
    # 빈 PYTHONPATH 항목 등으로 들어온 현재 폴더 제거
    kept = [p for p in sys.path[1:] if os.path.normcase(os.path.abspath(p or os.curdir)) != current]
    sys.path[:] = [package_root] + kept
    module = 'procodewave'
    if len(sys.argv) > 1 and sys.argv[1].startswith('--module='):
        module = sys.argv.pop(1).split('=', 1)[1]
    import runpy
    runpy.run_module(module, run_name='__main__', alter_sys=True)


if __name__ == '__main__':
    main()
