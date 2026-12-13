"""Backward-compatible facade over modular package."""
from core.action_execution.ui_and_edit import *  # noqa: F401,F403
from core.action_execution.store_and_dispatch import *  # noqa: F401,F403
from core.action_execution.web_self_healing import *  # noqa: F401,F403

from core.facade_utils import install_sync_facade
install_sync_facade('core.action_confirm', ['core.action_execution.ui_and_edit', 'core.action_execution.store_and_dispatch', 'core.action_execution.web_self_healing'])
