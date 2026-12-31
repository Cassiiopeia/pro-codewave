"""The only list of LLM engines: what each needs, costs and where it runs. Other code reads it from here"""
from dataclasses import dataclass
from typing import Dict, Tuple

from procodewave.i18n import N_

API_ENGINE = 'api'
CLAUDE_ENGINE = 'claude-cli'
CODEX_ENGINE = 'codex-cli'
COPILOT_ENGINE = 'copilot-cli'
CLI_EFFORTS = ('low', 'medium', 'high', 'xhigh')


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
    EngineSpec(name=CLAUDE_ENGINE, executable='claude', key_variables=(), can_choose_model=True, efforts=CLI_EFFORTS,
               max_round_trips=6, can_charge_money=True, is_billed_to_organization=False, can_run_on_fork_pull_requests=True,
               is_available_in_action=False, sign_in=N_('Run `claude` once and sign in.')),
    EngineSpec(name=CODEX_ENGINE, executable='codex', key_variables=(), can_choose_model=True, efforts=CLI_EFFORTS,
               max_round_trips=6, can_charge_money=True, is_billed_to_organization=False, can_run_on_fork_pull_requests=True,
               is_available_in_action=False, sign_in=N_('Run `codex login`.')),
    EngineSpec(name=COPILOT_ENGINE, executable='copilot', key_variables=('COPILOT_GITHUB_TOKEN',), can_choose_model=False,
               efforts=(), max_round_trips=3, can_charge_money=True, is_billed_to_organization=True,
               can_run_on_fork_pull_requests=False, is_available_in_action=True,
               sign_in=N_('Run `copilot` and `/login`; in GitHub Actions give `copilot-requests: write`.')),
)}
