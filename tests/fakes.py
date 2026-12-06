"""Model palsu API Endstone, mengikuti semantik yang TERDOKUMENTASI:
  * Inventory.add_item(*stacks) -> dict[int, ItemStack] berisi yang TIDAK muat.
  * Inventory.remove_item(*stacks) -> dict berisi yang tidak bisa dihapus.
  * ItemType.get(name), ItemStack(type, amount), item_meta (salinan), set_item_meta.
Ini bukan server asli; verifikasi akhir tetap di Tahap 8.
"""
from __future__ import annotations

KNOWN = {
    "minecraft:diamond": 64, "minecraft:emerald": 64, "minecraft:ender_pearl": 16,
    "minecraft:diamond_sword": 1, "minecraft:dirt": 64, "minecraft:cake": 1,
}


class FakeItemType:
    def __init__(self, ident, max_stack):
        self.id, self.max_stack_size = ident, max_stack

    @staticmethod
    def get(name):
        if name not in KNOWN:
            return None
        return FakeItemType(name, KNOWN[name])


class FakeMeta:
    def __init__(self):
        self.display_name, self.lore, self._ench = "", [], {}
        self.reject_enchants = False

    def add_enchant(self, ident, level, force=False):
        if self.reject_enchants or ident == "minecraft:bogus":
            return False
        self._ench[ident] = level
        return True

    def clone(self):
        m = FakeMeta()
        m.display_name, m.lore, m._ench = self.display_name, list(self.lore), dict(self._ench)
        return m

    def key(self):
        return (self.display_name, tuple(self.lore), tuple(sorted(self._ench.items())))


class FakeItemStack:
    def __init__(self, type, amount=1, data=0):
        self.type_id, self.amount, self.data = type, amount, data
        self._meta = FakeMeta()

    @property
    def item_meta(self):
        return self._meta.clone()

    def set_item_meta(self, meta):
        self._meta = meta.clone()
        return True

    def is_similar(self, other):
        return (self.type_id == other.type_id and self.data == other.data
                and self._meta.key() == other._meta.key())

    def copy(self, amount=None):
        s = FakeItemStack(self.type_id, self.amount if amount is None else amount, self.data)
        s._meta = self._meta.clone()
        return s


class FakeInventory:
    def __init__(self, size=36):
        self.slots = [None] * size
        self.broken_remove = False

    def add_item(self, *stacks):
        leftovers = {}
        for i, st in enumerate(stacks):
            remaining = st.amount
            cap = KNOWN[st.type_id]
            for s in self.slots:                       # 1) isi stack serupa
                if s is not None and remaining and s.is_similar(st) and s.amount < cap:
                    put = min(cap - s.amount, remaining)
                    s.amount += put
                    remaining -= put
            for idx, s in enumerate(self.slots):       # 2) slot kosong
                if remaining and s is None:
                    put = min(cap, remaining)
                    self.slots[idx] = st.copy(put)
                    remaining -= put
            if remaining:
                leftovers[i] = st.copy(remaining)
        return leftovers

    def remove_item(self, *stacks):
        leftovers = {}
        for i, st in enumerate(stacks):
            remaining = st.amount
            if self.broken_remove:
                leftovers[i] = st.copy(remaining)
                continue
            for idx, s in enumerate(self.slots):
                if s is not None and remaining and s.is_similar(st):
                    take = min(s.amount, remaining)
                    s.amount -= take
                    remaining -= take
                    if s.amount == 0:
                        self.slots[idx] = None
            if remaining:
                leftovers[i] = st.copy(remaining)
        return leftovers

    def count(self, type_id):
        return sum(s.amount for s in self.slots if s is not None and s.type_id == type_id)

    def snapshot(self):
        return [(s.type_id, s.amount, s._meta.key()) if s else None for s in self.slots]

    def fill(self, type_id="minecraft:dirt"):
        for i in range(len(self.slots)):
            if self.slots[i] is None:
                self.slots[i] = FakeItemStack(type_id, KNOWN[type_id])


class FakeAddress:
    def __init__(self, hostname):
        self.hostname, self.port = hostname, 19132

    def __str__(self):
        return f"{self.hostname}:{self.port}"


class FakePlayer:
    def __init__(self, name="Steve", size=36, ip="203.0.113.10", uid=None):
        import uuid as _uuid
        self.name = name
        self.inventory = FakeInventory(size)
        self.unique_id = uid or _uuid.uuid5(_uuid.NAMESPACE_DNS, name)   # UUID asli, bukan str
        self.address = FakeAddress(ip)
        self.messages, self.forms = [], []

    def send_message(self, text):
        self.messages.append(text)

    def send_form(self, form):
        self.forms.append(form)


class FakeItemFactory:
    def get_item_meta(self, _type):
        return FakeMeta()


class FakeServer:
    def __init__(self):
        self.players = []
        self.vanish_after = None   # setelah N kali akses, semua pemain "keluar"
        self.scheduler = FakeScheduler()
        self.plugin_manager = FakePluginManager()
        self.command_sender = object()
        self.item_factory = FakeItemFactory()
        self.dispatched = []
        self.fail_on = set()      # potongan teks command yang dibuat gagal (return False)
        self.raise_on = set()

    @property
    def online_players(self):
        if self.vanish_after is not None:
            if self.vanish_after <= 0:
                return []
            self.vanish_after -= 1
        return list(self.players)

    def dispatch_command(self, sender, line):
        assert sender is self.command_sender, "harus dijalankan oleh console"
        if any(t in line for t in self.raise_on):
            raise RuntimeError("boom")
        if any(t in line for t in self.fail_on):
            return False
        self.dispatched.append(line)
        return True


class FakeLogger:
    def __init__(self):
        self.lines = []

    def _add(self, lvl, msg):
        self.lines.append((lvl, msg))

    def info(self, m): self._add("info", m)
    def warning(self, m): self._add("warning", m)
    def error(self, m): self._add("error", m)
    def critical(self, m): self._add("critical", m)


class FakeActionForm:
    """Meniru endstone.form.ActionForm: ActionForm(title=, content=), add_button(text, icon, on_click)."""

    def __init__(self, title="", content="", **_):
        self.title, self.content = title, content
        self.buttons = []          # (text, icon, on_click)
        self.on_close = None

    def add_button(self, text, icon=None, on_click=None):
        self.buttons.append((text, icon, on_click))
        return self

    def click(self, index, player):
        cb = self.buttons[index][2]
        assert cb is not None, "tombol tanpa on_click"
        cb(player)


class RecordingPlayer(FakePlayer):
    pass


class FakeTask:
    def __init__(self):
        self.cancelled = False

    def cancel(self):
        self.cancelled = True


class FakeScheduler:
    def __init__(self):
        self.tasks = []

    def run_task(self, plugin, fn, delay=0, period=0):
        task = FakeTask()
        self.tasks.append((fn, delay, period, task))
        return task


class FakePluginManager:
    def __init__(self):
        self.disabled = []

    def disable_plugin(self, plugin):
        self.disabled.append(plugin)


class FakePluginBase:
    """Meniru endstone.plugin.Plugin yang dipakai plugin kita (hanya anggota terverifikasi)."""
    api_version = None
    prefix = None
    commands = None
    permissions = None

    def __init__(self):
        self.fake_data_dir = None
        self.fake_logger = FakeLogger()
        self.fake_server = FakeServer()
        self.registered = []
        self._config = None

    logger = property(lambda self: self.fake_logger)
    server = property(lambda self: self.fake_server)

    @property
    def data_folder(self):
        from pathlib import Path
        return Path(self.fake_data_dir)

    def save_default_config(self):
        import shutil
        from pathlib import Path
        self.data_folder.mkdir(parents=True, exist_ok=True)
        dst = self.data_folder / "config.toml"
        if not dst.exists():
            src = Path(__file__).resolve().parents[1] / "src/endstone_advent_calendar/config.toml"
            shutil.copy(src, dst)

    @property
    def config(self):
        return self._config if self._config is not None else self.reload_config()

    def reload_config(self):
        import tomllib
        self._config = tomllib.loads((self.data_folder / "config.toml").read_text(encoding="utf-8"))
        return self._config

    def register_events(self, listener):
        self.registered.append(listener)


class FakePlayerJoinEvent:
    def __init__(self, player):
        self.player = player
