"""Backward-compatible facade over modular package."""
from core.critic.checks import *  # noqa: F401,F403
from core.critic.llm_eval import *  # noqa: F401,F403
from core.critic.refiner_and_guards import *  # noqa: F401,F403

from core.facade_utils import install_sync_facade
install_sync_facade('core.critic_loop', ['core.critic.checks', 'core.critic.llm_eval', 'core.critic.refiner_and_guards'])
