"""GitHub Copilot CLI engine: the command, its environment, when not to run it and why it failed"""
import json
import os
import re
from pathlib import Path
from typing import Dict, List, Tuple

from procodewave.core.redact import mask_patterns
from procodewave.engine_table import COPILOT_ENGINE  # noqa: F401 - callers of the Copilot rules use it
from procodewave.i18n import N_, t

_SETTINGS_URL = 'https://github.com/settings/copilot'
TRAINING_NOTICE = N_('Copilot on a personal plan: GitHub may use this content to train its models unless you turn '
                     'that off at {url}. In an organization repository the usage is billed to the organization.')
# anything that could widen what the CLI may do, or send the diff to a model that costs money (own provider keys)
_DROPPED_VARIABLES = re.compile(
    r'^(COPILOT_(ALLOW_ALL|MODEL|PROVIDER.*|CUSTOM_INSTRUCTIONS_DIRS|ASSISTED_APPROVAL)|'
    r'GITHUB_COPILOT_PROMPT_MODE_.*|PROCODEWAVE_LLM_API_KEY|ANTHROPIC_API_KEY|OPENAI_API_KEY)$')
# other credentials of a workflow job, which the CLI has no use for
_CREDENTIAL_VARIABLES = re.compile(r'(TOKEN|SECRET|PASSWORD|API_?KEY)', re.IGNORECASE)
# the CLI documents no error text for a spent allowance, so these are words we expect in it
_LIMIT_WORDS = re.compile(r'quota|allowance|credit|rate.?limit|limit (reached|exceeded)|premium request|\b(402|429)\b',
                          re.IGNORECASE)
_DENIED_WORDS = re.compile(r'authenticat|unauthori[sz]ed|forbidden|permission|polic(y|ies)|not enabled|\b(401|403)\b',
                           re.IGNORECASE)


def command(executable: str) -> List[str]:
    """No tools, no MCP servers, no instruction files; the model is always chosen by Copilot"""
    # JSON events: the text output renders the Markdown, which loses the headings the report is checked for
    return [executable, '--output-format', 'json', '--no-color', '--stream=off', '--no-ask-user', '--no-auto-update',
            '--disable-client-telemetry', '--disable-builtin-mcps', '--no-custom-instructions',
            '--available-tools=', '--deny-tool=shell', '--deny-tool=write', '--deny-tool=url', '--deny-tool=memory',
            '--model', 'auto']


def read_events(output: str) -> Tuple[str, str]:
    """JSON lines of the CLI > (final answer, error messages)"""
    answers, errors = [], []
    # only '\n' ends an event: U+2028 and U+2029 may stand inside the answer
    for line in (output or '').split('\n'):
        try:
            event = json.loads(line)
            kind, data = str(event.get('type') or ''), event.get('data') or {}
        except (ValueError, AttributeError):
            continue
        if kind == 'assistant.message' and data.get('content'):
            answers.append((data.get('phase') == 'final_answer', str(data['content'])))
        elif 'error' in kind:
            errors.append('Error: {}'.format(data.get('message') or kind))
    finals = [text for is_final, text in answers if is_final]
    # without the phase mark: the last message
    answer = '\n'.join(finals) if finals else (answers[-1][1] if answers else '')
    return answer, '\n'.join(errors)


def environment(empty_dir: str) -> Dict[str, str]:
    env = {k: v for k, v in os.environ.items() if not _DROPPED_VARIABLES.match(k)}
    # a token was handed to us (Actions): use only that one and none of this machine's Copilot settings.
    # Without it the person's own login is used, which lives in their Copilot folder
    if env.get('COPILOT_GITHUB_TOKEN'):
        env = {k: v for k, v in env.items() if k == 'COPILOT_GITHUB_TOKEN' or not _CREDENTIAL_VARIABLES.search(k)}
        env['COPILOT_HOME'] = str(Path(empty_dir) / 'copilot-home')
    return env


def failure_note(exit_code: int, error_output: str) -> str:
    """One line for the report: what stopped the review, with the last line the CLI printed"""
    lines = [line.strip() for line in (error_output or '').splitlines() if line.strip()]
    detail = next((line for line in lines if line.lower().startswith('error')), lines[-1] if lines else '')
    # mask first, then cut: half a token does not match the patterns
    token = os.environ.get('COPILOT_GITHUB_TOKEN')
    if token:
        detail = detail.replace(token, '***')
    detail = mask_patterns(detail)[:200]
    if _LIMIT_WORDS.search(error_output or ''):
        reason = t('Copilot review did not run: the allowance or a usage limit appears to be used up.')
    elif _DENIED_WORDS.search(error_output or ''):
        reason = t('Copilot review did not run: the token or account was not accepted '
                   '(`copilot-requests: write` and a Copilot plan are needed).')
    else:
        reason = t('Copilot review did not run: the CLI failed (exit {code}).', code=exit_code)
    return reason + (' `{}`'.format(detail.replace('`', "'")) if detail else '')


def skip_reason() -> str:
    """GitHub Actions: never on a fork's pull request, and on an organization's bill only when asked"""
    if os.environ.get('GITHUB_ACTIONS') != 'true':
        return ''
    try:
        event = json.loads(Path(os.environ['GITHUB_EVENT_PATH']).read_text(encoding='utf-8'))
    except (KeyError, OSError, ValueError):
        return t('Copilot review skipped: the event could not be read.')
    return _fork_reason(event) or _billing_reason(event)


def _billing_reason(event: dict) -> str:
    owner = ((event.get('repository') or {}).get('owner') or {}).get('type')
    if owner == 'User':
        return ''
    if owner != 'Organization':
        return t('Copilot review skipped: the event does not say who owns the repository (rules results only).')
    if os.environ.get('PROCODEWAVE_COPILOT_ORGANIZATION_BILLING') == 'true':
        return ''
    return t("Copilot review skipped: in an organization repository the organization is billed. "
             "Set `copilot-organization-billing: 'true'` to run it.")


def _fork_reason(event: dict) -> str:
    here = (event.get('repository') or {}).get('full_name')
    if event.get('pull_request'):
        head = (event['pull_request'].get('head') or {}).get('repo')
    elif event.get('workflow_run'):
        head = event['workflow_run'].get('head_repository')
    elif (event.get('issue') or {}).get('pull_request'):
        head = None  # a comment event does not say where the branch comes from
    else:
        return ''
    if not head or head.get('full_name') != here:
        return t('Copilot review skipped: pull request from a fork (rules results only).')
    return ''


def training_notice() -> str:
    return t(TRAINING_NOTICE, url=_SETTINGS_URL)


def training_notice_once(home: Path) -> str:
    """The notice the first time on this computer, '' afterwards"""
    marker = Path(home) / 'copilot-notice-shown'
    if marker.exists():
        return ''
    try:
        marker.parent.mkdir(parents=True, exist_ok=True)
        marker.write_text('1\n', encoding='utf-8')
    except OSError:  # a read-only home: showing it again is better than not at all
        pass
    return training_notice()
