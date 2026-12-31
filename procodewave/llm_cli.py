"""Run an installed agent CLI (claude, codex, copilot) with no way to read files: it judges only the text we send"""
import json
import os
import subprocess
import tempfile
from pathlib import Path
from typing import Callable, List, Optional

from procodewave import llm_api, llm_copilot
from procodewave.core.trust import safe_which
from procodewave.engine_table import CLAUDE_ENGINE, CLI_EFFORTS, CODEX_ENGINE, COPILOT_ENGINE, ENGINES
from procodewave.i18n import get_language

CLI_TIMEOUT_SECONDS = 1800  # xhigh took 5 minutes on a 120k character diff
# fixed here so that the reviewer's own settings do not change what a review finds (#190)
CLI_REASONING_EFFORT = 'xhigh'  # lowered with the `llm.effort` setting
_CODEX_FALLBACK_EFFORT = 'high'  # for codex models that do not take xhigh
CLAUDE_DEFAULT_MODEL = llm_api.ANTHROPIC_DEFAULT_MODEL  # used when no model is configured
_CLAUDE_LANGUAGES = {'en': 'english', 'ko': 'korean'}
# a model name of ours means nothing to these, so their own default stays
_CLAUDE_OTHER_PROVIDERS = ('CLAUDE_CODE_USE_BEDROCK', 'CLAUDE_CODE_USE_VERTEX', 'CLAUDE_CODE_USE_FOUNDRY',
                           'ANTHROPIC_BASE_URL')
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


def _claude_user_environment() -> dict:
    folder = os.environ.get('CLAUDE_CONFIG_DIR') or str(Path.home() / '.claude')
    try:
        env = json.loads((Path(folder) / 'settings.json').read_text(encoding='utf-8-sig')).get('env')
    except (OSError, ValueError, AttributeError):  # no or unreadable settings: nothing to take over
        return {}
    return env if isinstance(env, dict) else {}


def used_model(engine: str, model: str) -> str:
    """The model the engine is asked for; empty when the engine picks it"""
    if engine == COPILOT_ENGINE:
        return ''
    if model or engine != CLAUDE_ENGINE:
        return model
    env = {**_claude_user_environment(), **os.environ}
    is_other = any(str(env.get(name) or '').lower() not in ('', '0', 'false') for name in _CLAUDE_OTHER_PROVIDERS)
    return '' if is_other else CLAUDE_DEFAULT_MODEL


def used_effort(engine: str, effort: str = '') -> str:
    """Empty when the engine offers no such setting"""
    if engine not in ENGINES or not ENGINES[engine].efforts:
        return ''
    return effort if effort in CLI_EFFORTS else CLI_REASONING_EFFORT


def _claude_settings_file(folder: str, effort: str) -> str:
    # a file, not an argument: claude.cmd passes arguments through cmd.exe, which breaks the quotes of JSON
    language = get_language()
    path = Path(folder) / 'settings.json'
    path.write_text(json.dumps({'language': _CLAUDE_LANGUAGES.get(language, language), 'outputStyle': 'default',
                                'env': _claude_environment(effort)}), encoding='utf-8')
    return str(path)


def build_command(engine: str, executable: str, model: str, effort: str = '') -> List[str]:
    if engine == COPILOT_ENGINE:
        # the model setting is ignored: automatic selection only
        return llm_copilot.command(executable)
    if engine == CLAUDE_ENGINE:
        # no tools: the model judges only the text it is given, whatever the settings files say
        # safe-mode: no hooks, CLAUDE.md or plugins; user settings only (login), never project settings
        args = [executable, '-p', '--safe-mode', '--strict-mcp-config', '--no-session-persistence',
                '--tools=', '--setting-sources', 'user', '--output-format', 'text']
        # user settings are still read for the login, so what would change the answer is overridden
        args += ['--effort', used_effort(engine, effort)]
        model = used_model(engine, model)
    elif engine == CODEX_ENGINE:
        # same for codex: tools off, on top of the read-only sandbox
        args = [executable, 'exec', '--sandbox', 'read-only', '--skip-git-repo-check', '--color', 'never',
                '--ignore-user-config', '--ignore-rules', '--ephemeral', '-c', 'web_search=disabled',
                '-c', 'model_reasoning_effort=' + used_effort(engine, effort)]
        for feature in _CODEX_DISABLED_FEATURES:
            args += ['--disable', feature]
    else:
        raise ValueError('unsupported engine: ' + engine)
    return args + (['--model', model] if model else [])


def _is_effort_rejected(error_output: str) -> bool:
    # codex prints the effort in its header too, so only error lines count
    return any('ERROR' in line and ('effort' in line or 'xhigh' in line) for line in error_output.splitlines())


def _claude_environment(effort: str) -> dict:
    """Variables that win over the command line and settings"""
    return {'CLAUDE_CODE_EFFORT_LEVEL': effort, 'CLAUDE_CODE_DISABLE_AUTO_MEMORY': '1'}


def _run(args: List[str], prompt: str, cwd: Optional[str]) -> str:
    # only copilot gets a narrowed environment; the others run as the person's own tool
    is_copilot = Path(args[0]).stem == 'copilot'
    env = llm_copilot.environment(cwd) if is_copilot else None
    if Path(args[0]).stem == 'claude':
        env = {**os.environ, **_claude_environment(args[args.index('--effort') + 1])}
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
             runner: Optional[Callable] = None, effort: str = '', used: Optional[dict] = None) -> str:
    """The answer as text. `used['effort']` gets the effort that produced it"""
    name = ENGINES[engine].executable
    # which: also finds .cmd on Windows
    executable = safe_which(name, Path(cwd) if cwd else None)
    if not executable:
        raise RuntimeError(name + ' CLI not found')
    # long prompts go to stdin, not argv (Windows command line limit)
    # empty folder, not the repository: no project settings or instruction files are picked up
    with tempfile.TemporaryDirectory(prefix='procodewave-llm-') as empty_dir:
        args = build_command(engine, executable, model, effort)
        if engine == CLAUDE_ENGINE:
            args += ['--settings', _claude_settings_file(empty_dir, used_effort(engine, effort))]
        prompt = system + '\n\n' + user
        used = used if used is not None else {}
        used['effort'] = used_effort(engine, effort)
        try:
            return (runner or _run)(args, prompt, empty_dir)
        except CliFailure as error:
            if engine != CODEX_ENGINE or not _is_effort_rejected(error.error_output):
                raise
            used['effort'] = _CODEX_FALLBACK_EFFORT
            args = build_command(engine, executable, model, _CODEX_FALLBACK_EFFORT)
            return (runner or _run)(args, prompt, empty_dir)
