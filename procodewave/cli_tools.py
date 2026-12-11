"""tools 명령"""
import argparse

from procodewave import tools


def cmd_tools(args: argparse.Namespace) -> int:
    if args.tools_command == 'list':
        for spec in tools.TOOLS.values():
            state = '설치됨' if tools.is_installed(spec) else '없음'
            print(f'{spec.name:<8} {spec.version:<8} {state}')
        return 0
    failed = 0
    for name in args.names or list(tools.TOOLS):
        if name not in tools.TOOLS:
            print(f'알 수 없는 도구: {name} (가능: {", ".join(tools.TOOLS)})')
            return 2
        _, reason = tools.ensure_tool(name, True)
        print(reason or f'{name}: 준비됨')
        failed += bool(reason)
    return 1 if failed else 0
