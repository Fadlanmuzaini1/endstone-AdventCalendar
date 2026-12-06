"""Pemberian hadiah (item & command).

Semua method di sini berjalan di THREAD SERVER (API inventory/command Endstone
bersifat sinkron), dan tidak melakukan I/O berat.

Kontrak hasil (RewardStatus) yang dipakai alur klaim (Tahap 4/7):

  OK              Semua hadiah diberikan.            -> klaim di-COMMIT.
  INVENTORY_FULL  Tidak ada yang tersisa di pemain.  -> klaim DIBATALKAN (boleh coba lagi).
  FAILED          Tidak ada efek samping.            -> klaim DIBATALKAN (boleh coba lagi).
  PARTIAL         Sebagian hadiah SUDAH diberikan dan tidak bisa ditarik
                  kembali.                           -> klaim di-COMMIT (mencegah
                                                        hadiah ganda) + log ERROR/CRITICAL
                                                        agar admin menindaklanjuti.

Penanganan kegagalan:
  * Item: ditambahkan per-chunk (<= max stack). Jika ada yang tidak muat atau
    terjadi error, semua yang sudah masuk ditarik kembali lewat remove_item.
    Bila penarikan kembali gagal sebagian -> PARTIAL.
  * Command: semua command divalidasi/disubstitusi lebih dulu. Command pertama
    gagal -> FAILED (tak ada efek). Command berikutnya gagal -> PARTIAL, karena
    command sebelumnya tidak bisa dibatalkan.
  * Keterbatasan: nilai balik dispatch_command hanya menandakan command
    ditemukan/dieksekusi; kegagalan semantik di dalam game (mis. selector tanpa
    target) tidak selalu terdeteksi.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from typing import Any

from endstone.inventory import ItemStack, ItemType

from endstone_advent_calendar.config_validator import (
    CommandReward,
    ItemReward,
    ItemSpec,
    PluginConfig,
    Reward,
)
from endstone_advent_calendar.utils import apply_placeholders, safe_player_name


class RewardStatus(Enum):
    OK = "ok"
    INVENTORY_FULL = "inventory-full"
    FAILED = "failed"
    PARTIAL = "partial"


@dataclass(frozen=True)
class RewardResult:
    status: RewardStatus
    detail: str = ""

    @property
    def should_commit(self) -> bool:
        """Apakah klaim harus dicatat sebagai sudah diklaim."""
        return self.status in (RewardStatus.OK, RewardStatus.PARTIAL)


class RewardBuildError(Exception):
    """Item tidak dapat dibangun dari konfigurasi."""


def humanize_identifier(identifier: str) -> str:
    """'minecraft:golden_apple' -> 'Golden Apple'."""
    return identifier.split(":", 1)[-1].replace("_", " ").title()


class RewardManager:
    def __init__(self, server: Any, logger: Any) -> None:
        self._server = server
        self._log = logger
        self._rewards: dict[int, Reward] = {}
        self._prefix = ""

    # ------------------------------------------------------------- loading
    def refresh(self, config: PluginConfig) -> list[str]:
        """Muat reward dari config; kembalikan daftar error dry-run.

        Setiap item dibangun sekali (tanpa diberikan) untuk mendeteksi
        identifier/enchantment yang ditolak server SEBELUM ada pemain yang
        mengklaim. Reward bermasalah dinonaktifkan; sisanya tetap jalan.
        """
        errors: list[str] = []
        valid: dict[int, Reward] = {}
        for day, reward in config.rewards.items():
            if isinstance(reward, ItemReward):
                try:
                    for spec in reward.items:
                        self._resolve_type(spec.identifier)
                        self._make_stack(spec, 1)
                except Exception as exc:  # noqa: BLE001 - laporkan apa pun penyebabnya
                    errors.append(f"rewards.{day}: dinonaktifkan - {exc}")
                    continue
            valid[day] = reward
        self._rewards = valid
        self._prefix = config.messages.get("prefix", "")
        return errors

    def count(self) -> int:
        return len(self._rewards)

    def has_reward(self, day: int) -> bool:
        return day in self._rewards

    def get_reward(self, day: int) -> Reward | None:
        return self._rewards.get(day)

    def describe(self, day: int) -> str:
        """Nama hadiah singkat untuk GUI."""
        reward = self._rewards.get(day)
        if reward is None:
            return "Belum diatur"
        if reward.display_name:
            return reward.display_name
        if isinstance(reward, ItemReward):
            parts = [f"{s.amount}x {s.name or humanize_identifier(s.identifier)}"
                     for s in reward.items]
            if len(parts) > 2:
                return ", ".join(parts[:2]) + f" +{len(parts) - 2} lainnya"
            return ", ".join(parts)
        return "Hadiah Kejutan"

    # --------------------------------------------------------------- giving
    def give(self, player: Any, day: int) -> RewardResult:
        reward = self._rewards.get(day)
        if reward is None:
            return RewardResult(RewardStatus.FAILED, "reward tidak dikonfigurasi")
        if isinstance(reward, ItemReward):
            return self._give_items(player, day, reward)
        if isinstance(reward, CommandReward):
            return self._run_commands(player, day, reward)
        return RewardResult(RewardStatus.FAILED, "tipe reward tidak dikenal")

    # ---- item
    def _resolve_type(self, identifier: str) -> Any:
        """Pastikan identifier dikenal server (ItemType.get bisa None atau raise)."""
        try:
            item_type = ItemType.get(identifier)
        except Exception as exc:  # noqa: BLE001
            raise RewardBuildError(f"item tidak dikenal: {identifier} ({exc})") from exc
        if item_type is None:
            raise RewardBuildError(f"item tidak dikenal: {identifier}")
        return item_type

    def _make_stack(self, spec: ItemSpec, amount: int) -> Any:
        stack = ItemStack(spec.identifier, amount)
        if spec.name or spec.lore or spec.enchantments:
            meta = stack.item_meta
            if meta is None:  # versi API terbaru: item_meta bisa None
                meta = self._server.item_factory.get_item_meta(spec.identifier)
            if spec.name:
                meta.display_name = spec.name
            if spec.lore:
                meta.lore = list(spec.lore)
            for ench_id, level in spec.enchantments:
                # force=True: hormati level yang ditulis admin.
                if not meta.add_enchant(ench_id, level, True):
                    raise RewardBuildError(
                        f"enchantment ditolak untuk {spec.identifier}: {ench_id} level {level}"
                    )
            if not stack.set_item_meta(meta):
                raise RewardBuildError(f"meta tidak dapat diterapkan pada {spec.identifier}")
        return stack

    def _give_items(self, player: Any, day: int, reward: ItemReward) -> RewardResult:
        inventory = player.inventory
        given: list[tuple[ItemSpec, int]] = []  # (spec, jumlah yang BENAR-BENAR masuk)
        try:
            for spec in reward.items:
                max_stack = max(1, int(self._resolve_type(spec.identifier).max_stack_size))
                remaining = spec.amount
                while remaining > 0:
                    chunk = min(remaining, max_stack)
                    leftover = inventory.add_item(self._make_stack(spec, chunk))
                    left_amount = sum(s.amount for s in leftover.values())
                    stored = chunk - left_amount
                    if stored > 0:
                        given.append((spec, stored))
                    if left_amount > 0:
                        return self._abort_items(inventory, given, day, RewardStatus.INVENTORY_FULL,
                                                 "inventory penuh")
                    remaining -= chunk
        except Exception as exc:  # noqa: BLE001
            self._log.error(f"[hari {day}] error saat memberi item ke {player.name}: {exc}")
            return self._abort_items(inventory, given, day, RewardStatus.FAILED, str(exc))
        return RewardResult(RewardStatus.OK)

    def _abort_items(self, inventory: Any, given: list[tuple[ItemSpec, int]], day: int,
                     status: RewardStatus, detail: str) -> RewardResult:
        """Tarik kembali item yang sudah masuk. Gagal sebagian -> PARTIAL."""
        clean = True
        for spec, amount in reversed(given):
            try:
                leftover = inventory.remove_item(self._make_stack(spec, amount))
                if leftover:
                    clean = False
            except Exception as exc:  # noqa: BLE001
                clean = False
                self._log.error(f"[hari {day}] rollback item {spec.identifier} gagal: {exc}")
        if clean:
            return RewardResult(status, detail)
        self._log.critical(
            f"[hari {day}] rollback item TIDAK tuntas; sebagian item tertinggal di pemain. "
            f"Klaim dicatat sebagai selesai untuk mencegah hadiah ganda."
        )
        return RewardResult(RewardStatus.PARTIAL, f"{detail}; rollback tidak tuntas")

    # ---- command
    def _run_commands(self, player: Any, day: int, reward: CommandReward) -> RewardResult:
        name = safe_player_name(player.name)
        if name is None:
            self._log.error(f"[hari {day}] nama pemain tidak aman untuk command: {player.name!r}")
            return RewardResult(RewardStatus.FAILED, "nama pemain tidak aman")

        lines = [apply_placeholders(c, player=name, day=day, prefix=self._prefix)
                 for c in reward.commands]
        sender = self._server.command_sender
        executed = 0
        for line in lines:
            try:
                ok = bool(self._server.dispatch_command(sender, line))
            except Exception as exc:  # noqa: BLE001
                self._log.error(f"[hari {day}] command melempar error: '{line}': {exc}")
                ok = False
            if not ok:
                if executed == 0:
                    self._log.error(f"[hari {day}] command gagal: '{line}' (tidak ada efek)")
                    return RewardResult(RewardStatus.FAILED, f"command gagal: {line}")
                self._log.error(
                    f"[hari {day}] command ke-{executed + 1}/{len(lines)} gagal: '{line}'. "
                    f"{executed} command sebelumnya SUDAH dijalankan untuk {name}; "
                    f"klaim dicatat selesai. Tinjau manual."
                )
                return RewardResult(RewardStatus.PARTIAL, f"command gagal: {line}")
            executed += 1
        return RewardResult(RewardStatus.OK)
