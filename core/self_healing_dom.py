"""Backward-compatible facade over modular package."""
from core.dom_healing.store import *  # noqa: F401,F403
from core.dom_healing.parser import *  # noqa: F401,F403
from core.dom_healing.extractors import *  # noqa: F401,F403

from core.facade_utils import install_sync_facade
install_sync_facade('core.self_healing_dom', ['core.dom_healing.store', 'core.dom_healing.parser', 'core.dom_healing.extractors'])
