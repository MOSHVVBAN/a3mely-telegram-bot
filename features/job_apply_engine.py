"""Backward-compatible facade over modular package."""
from features.job_apply.constants import *  # noqa: F401,F403
from features.job_apply.storage import *  # noqa: F401,F403
from features.job_apply.skills_and_pricing import *  # noqa: F401,F403
from features.job_apply.proposal_and_gates import *  # noqa: F401,F403

from core.facade_utils import install_sync_facade
install_sync_facade('features.job_apply_engine', ['features.job_apply.constants', 'features.job_apply.storage', 'features.job_apply.skills_and_pricing', 'features.job_apply.proposal_and_gates'])
