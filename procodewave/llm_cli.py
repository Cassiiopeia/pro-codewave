"""Run an installed agent CLI (claude, codex, copilot) with no way to read files: it judges only the text we send"""
import json
import subprocess
import tempfile
from pathlib import Path
from typing import Callable, List, Optional

from procodewave import llm_copilot
from procodewave.core.trust import safe_which

CLI_ENGINES = ('claude-cli', 'codex-cli', llm_copilot.COPILOT_ENGINE)
CLI_TIMEOUT_SECONDS = 900
# codex: every feature that reads files, runs commands or reaches outside. An unknown flag stops codex (no review),
# so a version that does not know one of these never runs unrestricted
_CODEX_DISABLED_FEATURES = ('shell_tool', 'unified_exec', 'shell_snapshot', 'view_image', 'apps', 'plugins',
                            'browser_use', 'browser_use_external', 'browser_use_full_cdp_access', 'in_app_browser',
                            'computer_use', 'multi_agent', 'multi_agent_v2', 'code_mode_host')


class CliFailure(RuntimeError):
    def __init__(self, exit_code: int, error_output: str):
        super().__init__('CLI exit {}'.format(exit_code))
        self.exit_code = exit_code
        self.error_output = error_output


def build_command(engine: str, executable: str, model: str) -> List[str]:
    if engine == llm_copilot.COPILOT_ENGINE:
        # the model setting is ignored: automatic selection only
        return llm_copilot.command(executable)
    if engine == 'claude-cli':
        # no tools: the model judges only the text it is given, whatever the settings files say
        # safe-mode: no hooks, CLAUDE.md or plugins; user settings only (login), never project settings
        args = [executable, '-p', '--safe-mode', '--strict-mcp-config', '--no-session-persistence',
                '--tools=', '--setting-sources', 'user', '--output-format', 'text']
    elif engine == 'codex-cli':
        # same for codex: tools off, on top of the read-only sandbox
        args = [executable, 'exec', '--sandbox', 'read-only', '--skip-git-repo-check', '--color', 'never',
                '--ignore-user-config', '--ignore-rules', '--ephemeral', '-c', 'web_search=disabled']
        for feature in _CODEX_DISABLED_FEATURES:
            args += ['--disable', feature]
    else:
        raise ValueError('unsupported engine: ' + engine)
    return args + (['--model', model] if model else [])


def _run(args: List[str], prompt: str, cwd: Optional[str]) -> str:
    # only copilot gets a narrowed environment; the others run as the person's own tool
    is_copilot = Path(args[0]).stem == 'copilot'
    env = llm_copilot.environment(cwd) if is_copilot else None
    done = subprocess.run(args, input=prompt, cwd=cwd, env=env, capture_output=True, text=True,
                          encoding='utf-8', errors='replace', timeout=CLI_TIMEOUT_SECONDS)
    answer, errors = llm_copilot.read_events(done.stdout) if is_copilot else (done.stdout, '')
    if done.returncode != 0 or (is_copilot and not answer):
        raise CliFailure(done.returncode, '\n'.join(filter(None, [done.stderr, errors])))
    return answer


def recording_runner(failures: List[CliFailure]) -> Callable:
    """The normal runner, keeping the failure for the report note"""
    def run(args: List[str], prompt: str, cwd: Optional[str]) -> str:
        try:
            return _run(args, prompt, cwd)
        except CliFailure as error:
            failures.append(error)
            raise
    return run


def call_cli(engine: str, model: str, system: str, user: str, cwd: Optional[str],
             runner: Optional[Callable] = None) -> str:
    name = engine.split('-')[0]
    # which: also finds .cmd on Windows
    executable = safe_which(name, Path(cwd) if cwd else None)
    if not executable:
        raise RuntimeError(name + ' CLI not found')
    # long prompts go to stdin, not argv (Windows command line limit)
    # empty folder, not the repository: no project settings or instruction files are picked up
    with tempfile.TemporaryDirectory(prefix='procodewave-llm-') as empty_dir:
        return (runner or _run)(build_command(engine, executable, model), system + '\n\n' + user, empty_dir)


def call_cli_text(engine: str, model: str, system: str, user: str, runner: Optional[Callable] = None) -> tuple:
    """(text answer, usage): the same prompt as call_cli; only claude reports what it used"""
    if engine != 'claude-cli':
        return call_cli(engine, model, system, user, None, runner), {}
    executable = safe_which('claude', None)
    if not executable:
        raise RuntimeError('claude CLI not found')
    args = build_command(engine, executable, model)
    args[args.index('--output-format') + 1] = 'json'
    with tempfile.TemporaryDirectory(prefix='procodewave-llm-') as empty_dir:
        done = json.loads((runner or _run)(args, system + '\n\n' + user, empty_dir))
    if done.get('is_error') or not isinstance(done.get('result'), str):
        raise RuntimeError('CLI gave no answer')
    return done['result'], _usage_of(done)


def _usage_of(done: dict) -> dict:
    used = done.get('usage') or {}
    input_tokens = sum(used.get(k, 0) for k in ('input_tokens', 'cache_creation_input_tokens', 'cache_read_input_tokens'))
    return {'input_tokens': input_tokens, 'output_tokens': used.get('output_tokens', 0),
            'cache_read_tokens': used.get('cache_read_input_tokens', 0)}


def call_cli_json(engine: str, model: str, system: str, user: str, schema: dict,
                  runner: Optional[Callable] = None) -> tuple:
    """(answer matching `schema`, {'input_tokens', 'output_tokens'}). Same isolation as call_cli"""
    if engine != 'claude-cli':
        raise ValueError('structured answers need claude-cli: ' + engine)
    executable = safe_which('claude', None)
    if not executable:
        raise RuntimeError('claude CLI not found')
    args = build_command(engine, executable, model)
    args[args.index('--output-format') + 1] = 'json'
    args += ['--json-schema', json.dumps(schema)]
    with tempfile.TemporaryDirectory(prefix='procodewave-llm-') as empty_dir:
        # a file, not an argument: the shared material is long, and only there is it reused from the prompt cache
        system_file = Path(empty_dir) / 'system.txt'
        system_file.write_text(system, encoding='utf-8')
        done = json.loads((runner or _run)(args + ['--system-prompt-file', str(system_file)], user, empty_dir))
    if done.get('is_error') or not isinstance(done.get('structured_output'), dict):
        raise RuntimeError('CLI gave no structured answer')
    return done['structured_output'], _usage_of(done)
