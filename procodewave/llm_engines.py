"""Every LLM engine in one table, and the one way to ask any of them: text in, text out. No engine gets file tools"""
from dataclasses import dataclass, field
from typing import Callable, Dict, List, Optional, Tuple

from procodewave import llm_api
from procodewave.i18n import N_, t
from procodewave.llm_cli import CLI_EFFORTS, call_cli, used_model
from procodewave.llm_copilot import COPILOT_ENGINE

API_ENGINE = 'api'
# how a CLI that keeps no conversation is shown the earlier turns; appended only, so the prefix stays cacheable
_EARLIER_REPLY = '\n\n# Your previous reply\n'
_NEXT_MESSAGE = '\n\n# Next message\n'


@dataclass(frozen=True)
class EngineSpec:
    name: str
    executable: str  # '' = spoken to over HTTP
    key_variables: Tuple[str, ...]
    can_choose_model: bool
    efforts: Tuple[str, ...]
    max_round_trips: int  # reading rounds; each call may ask for several files at once
    # no defaults below: an engine added without saying these does not load
    can_charge_money: bool
    is_billed_to_organization: bool
    can_run_on_fork_pull_requests: bool
    is_available_in_action: bool
    sign_in: str

    def __post_init__(self):
        for name in ('can_charge_money', 'is_billed_to_organization', 'can_run_on_fork_pull_requests', 'is_available_in_action'):
            if not isinstance(getattr(self, name), bool):
                raise ValueError('engine {}: {} must be True or False'.format(self.name, name))


ENGINES: Dict[str, EngineSpec] = {spec.name: spec for spec in (
    EngineSpec(name=API_ENGINE, executable='',
               key_variables=('PROCODEWAVE_LLM_API_KEY', 'ANTHROPIC_API_KEY', 'OPENAI_API_KEY'),
               can_choose_model=True, efforts=(), max_round_trips=6, can_charge_money=True, is_billed_to_organization=False,
               can_run_on_fork_pull_requests=True, is_available_in_action=True,
               sign_in=N_('Set an API key; an OpenAI compatible server is set with `llm.base_url`.')),
    EngineSpec(name='claude-cli', executable='claude', key_variables=(), can_choose_model=True, efforts=CLI_EFFORTS,
               max_round_trips=6, can_charge_money=True, is_billed_to_organization=False, can_run_on_fork_pull_requests=True,
               is_available_in_action=False, sign_in=N_('Run `claude` once and sign in.')),
    EngineSpec(name='codex-cli', executable='codex', key_variables=(), can_choose_model=True, efforts=CLI_EFFORTS,
               max_round_trips=6, can_charge_money=True, is_billed_to_organization=False, can_run_on_fork_pull_requests=True,
               is_available_in_action=False, sign_in=N_('Run `codex login`.')),
    EngineSpec(name=COPILOT_ENGINE, executable='copilot', key_variables=('COPILOT_GITHUB_TOKEN',), can_choose_model=False,
               efforts=(), max_round_trips=3, can_charge_money=True, is_billed_to_organization=True,
               can_run_on_fork_pull_requests=False, is_available_in_action=True,
               sign_in=N_('Run `copilot` and `/login`; in GitHub Actions give `copilot-requests: write`.')),
)}


@dataclass(frozen=True)
class Reply:
    text: str
    usage: dict = field(default_factory=dict)  # `model` and `effort` asked for, plus token counts where known
    note: str = ''  # something the report should say about this call


class Engine:
    def __init__(self, name: str, *, provider: str = '', api_key: str = '', base_url: str = '',
                 repo_root: Optional[str] = None, runner: Optional[Callable] = None,
                 http_post: Optional[Callable] = None):
        if name not in ENGINES:
            raise ValueError('unsupported engine: ' + name)
        self.spec = ENGINES[name]
        self._provider = provider
        self._api_key = api_key
        self._base_url = base_url
        self._repo_root = repo_root
        self._runner = runner
        self._http_post = http_post or llm_api.default_http_post

    def ask(self, messages: List[Dict[str, str]], *, model: str = '', effort: str = '') -> Reply:
        """`messages`: {role, text}; a system message, then user and assistant turns. Raises when there is no answer"""
        if len(messages) < 2 or messages[0]['role'] != 'system':
            raise ValueError('messages must start with a system message followed by a user message')
        if self.spec.name == API_ENGINE:
            model = model or llm_api.default_model(self._provider)
            text, usage, is_cut = llm_api.send(self._provider, model, self._api_key, self._base_url, messages,
                                               self._http_post)
            note = t('the answer was cut at the output limit, so findings may be missing') if is_cut else ''
            return Reply(text, {**usage, 'model': model, 'effort': ''}, note)
        used: Dict[str, str] = {}
        text = call_cli(self.spec.name, model, messages[0]['text'], _as_one_prompt(messages[1:]), self._repo_root,
                        self._runner, effort, used)
        return Reply(text, {'model': used_model(self.spec.name, model), 'effort': used.get('effort', '')})


def _as_one_prompt(turns: List[Dict[str, str]]) -> str:
    prompt = turns[0]['text']
    for turn in turns[1:]:
        prompt += (_EARLIER_REPLY if turn['role'] == 'assistant' else _NEXT_MESSAGE) + turn['text']
    return prompt
