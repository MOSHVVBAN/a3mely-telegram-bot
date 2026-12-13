"""Backward-compatible facade over modular package."""
from core.student.config_and_store import *  # noqa: F401,F403
from core.student.inference import *  # noqa: F401,F403
from core.student.confidence_and_tools import *  # noqa: F401,F403
from core.student.executor_and_eval import *  # noqa: F401,F403

from core.facade_utils import install_sync_facade
install_sync_facade('core.student_model', ['core.student.config_and_store', 'core.student.inference', 'core.student.confidence_and_tools', 'core.student.executor_and_eval'])
