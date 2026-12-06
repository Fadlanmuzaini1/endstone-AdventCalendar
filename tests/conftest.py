"""Stub modul `endstone` agar paket bisa diimpor tanpa server (hanya untuk test)."""
import sys
import types
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import fakes  # noqa: E402

if "endstone" not in sys.modules:
    pkg = types.ModuleType("endstone")

    plugin_mod = types.ModuleType("endstone.plugin")
    plugin_mod.Plugin = fakes.FakePluginBase

    inv_mod = types.ModuleType("endstone.inventory")
    inv_mod.ItemStack = fakes.FakeItemStack
    inv_mod.ItemType = fakes.FakeItemType

    form_mod = types.ModuleType("endstone.form")
    form_mod.ActionForm = fakes.FakeActionForm

    event_mod = types.ModuleType("endstone.event")
    event_mod.event_handler = lambda fn: fn
    event_mod.PlayerJoinEvent = fakes.FakePlayerJoinEvent

    for name, mod in (("plugin", plugin_mod), ("inventory", inv_mod), ("form", form_mod), ("event", event_mod)):
        setattr(pkg, name, mod)
        sys.modules[f"endstone.{name}"] = mod
    sys.modules["endstone"] = pkg
