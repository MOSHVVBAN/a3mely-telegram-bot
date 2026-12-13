"""Tiny helper so facade monkeypatching (e.g. unittest.mock.patch) propagates to sub-modules."""
from __future__ import annotations

import importlib
import sys
import types


def install_sync_facade(facade_name: str, submodule_names: list[str]) -> None:
    """Wrap a facade module so attribute sets/deletes sync to all its sub-modules."""
    mods = [importlib.import_module(m) for m in submodule_names]
    orig = sys.modules[facade_name]

    class _SyncFacade(types.ModuleType):
        def __setattr__(self, name: str, value: object) -> None:
            super().__setattr__(name, value)
            for m in mods:
                if hasattr(m, name):
                    setattr(m, name, value)

        def __delattr__(self, name: str) -> None:
            super().__delattr__(name)
            for m in mods:
                if hasattr(m, name):
                    try:
                        delattr(m, name)
                    except AttributeError:
                        pass

    wrapped = _SyncFacade(orig.__name__, orig.__doc__)
    wrapped.__dict__.update(orig.__dict__)
    sys.modules[facade_name] = wrapped
