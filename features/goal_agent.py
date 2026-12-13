"""Backward-compatible facade over modular package."""
from features.goals.store_and_parser import *  # noqa: F401,F403
from features.goals.crud import *  # noqa: F401,F403
from features.goals.runner_and_tools import *  # noqa: F401,F403

from core.facade_utils import install_sync_facade
install_sync_facade('features.goal_agent', ['features.goals.store_and_parser', 'features.goals.crud', 'features.goals.runner_and_tools'])
