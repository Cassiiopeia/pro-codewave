"""Run without importing any file of the scanned repository (the current directory).

    python <path>/procodewave/launch.py [--module=NAME] args...
`python -m` puts the current directory first on the import path, so code of the scanned repository could run.
"""
import os
import sys


def main() -> None:
    package_root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    current = os.path.normcase(os.getcwd())
    # drop the current directory brought in by an empty PYTHONPATH entry and the like
    kept = [p for p in sys.path[1:] if os.path.normcase(os.path.abspath(p or os.curdir)) != current]
    sys.path[:] = [package_root] + kept
    module = 'procodewave'
    if len(sys.argv) > 1 and sys.argv[1].startswith('--module='):
        module = sys.argv.pop(1).split('=', 1)[1]
    import runpy
    runpy.run_module(module, run_name='__main__', alter_sys=True)


if __name__ == '__main__':
    main()
