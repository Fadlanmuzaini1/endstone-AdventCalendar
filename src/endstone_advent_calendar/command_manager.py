"""Command /adventcalendar: definisi, parsing, otorisasi, dan routing.

Modul ini TIDAK menjalankan logika klaim/DB. Ia hanya:
  1. memecah argumen dengan aman,
  2. memeriksa izin di sisi server (Permissible.has_permission),
  3. memvalidasi argumen (nomor hari, nama pemain),
  4. meneruskan ke `AdminActions` yang diimplementasikan plugin (Tahap 7).

Desain argumen: Endstone mendaftarkan usage `[args: message]` sehingga seluruh
sisa baris diterima sebagai satu string; subcommand diurai di sini. Akibatnya
hint/autocomplete subcommand di klien Bedrock tidak tersedia (batasan yang
didokumentasikan di README). Izin admin diperiksa per-subcommand di sini karena
permission Endstone berlaku per command, bukan per subcommand.
"""

from __future__ import annotations

from typing import Any, Callable, Protocol, Sequence

from endstone_advent_calendar.utils import safe_player_name

USE_PERMISSION = "adventcalendar.command"
ADMIN_PERMISSION = "adventcalendar.admin"

# Dipakai langsung sebagai atribut kelas Plugin.
COMMANDS: dict[str, dict[str, Any]] = {
    "adventcalendar": {
        "description": "Buka Advent Calendar. Ketik /adventcalendar help untuk bantuan.",
        "usages": ["/adventcalendar [args: message]"],
        "permissions": [USE_PERMISSION],
    },
}
PERMISSIONS: dict[str, dict[str, Any]] = {
    USE_PERMISSION: {
        "description": "Izinkan pemain membuka Advent Calendar.",
        "default": True,
    },
    ADMIN_PERMISSION: {
        "description": "Izinkan penggunaan command administrasi Advent Calendar.",
        "default": "op",
    },
}

MAX_ARG_LEN = 200

PLAYER_HELP = (
    "§e/adventcalendar §7- buka kalender",
    "§e/adventcalendar help §7- tampilkan bantuan ini",
)
ADMIN_HELP = (
    "§6/adventcalendar admin §7- bantuan admin",
    "§6/adventcalendar admin reload §7- muat ulang config.toml",
    "§6/adventcalendar admin open <player> §7- buka kalender untuk pemain online",
    "§6/adventcalendar admin reset <player> <hari|all> §7- reset klaim",
    "§6/adventcalendar admin claim <player> <hari> §7- berikan hadiah via mekanisme klaim",
    "§6/adventcalendar admin preview §7- lihat kalender tanpa memberi hadiah",
    "§7Nama dengan spasi boleh ditulis dengan atau tanpa tanda kutip.",
)


class ParseError(ValueError):
    pass


class AdminActions(Protocol):
    """Diimplementasikan plugin. Semua dipanggil di thread server."""

    def open_calendar(self, player: Any, preview: bool = False) -> None: ...
    def admin_reload(self, sender: Any) -> None: ...
    def admin_open(self, sender: Any, target: str) -> None: ...
    def admin_reset(self, sender: Any, target: str, day: int | None) -> None: ...
    def admin_claim(self, sender: Any, target: str, day: int) -> None: ...


# ------------------------------------------------------------------ parsing
def tokenize(args: Sequence[str]) -> list[str]:
    """Pecah argumen menjadi token. Tanda kutip ganda mengelompokkan spasi.

    Menerima satu string utuh (usage `message`) maupun beberapa elemen.
    """
    line = " ".join(a for a in args if isinstance(a, str))
    if len(line) > 4 * MAX_ARG_LEN:
        raise ParseError("Perintah terlalu panjang.")
    tokens: list[str] = []
    cur: list[str] = []
    in_quote = False
    has_token = False
    for ch in line:
        if ch == '"':
            in_quote = not in_quote
            has_token = True
            continue
        if ch.isspace() and not in_quote:
            if has_token:
                tokens.append("".join(cur))
                cur, has_token = [], False
            continue
        cur.append(ch)
        has_token = True
    if in_quote:
        raise ParseError("Tanda kutip tidak berpasangan.")
    if has_token:
        tokens.append("".join(cur))
    return tokens


def parse_day(token: str, max_days: int) -> int | None:
    """Hari valid hanya digit ASCII 1..max_days. Tidak menerima '+5', '٣', '１２', '1e1'."""
    if not (isinstance(token, str) and token.isascii() and token.isdigit()) or len(token) > 3:
        return None
    value = int(token)
    return value if 1 <= value <= max_days else None


def parse_player_name(parts: Sequence[str]) -> str | None:
    """Gabungkan token menjadi nama pemain; tolak selector (@a, @p, ...) & karakter aneh."""
    name = " ".join(p.strip() for p in parts).strip()
    if not name or name.startswith("@"):
        return None
    return safe_player_name(name)


# -------------------------------------------------------------- permissions
def _is_player(sender: Any) -> bool:
    return hasattr(sender, "unique_id") and hasattr(sender, "send_form")


def is_admin(sender: Any) -> bool:
    """Otorisasi admin di server: permission node, atau level CONSOLE."""
    try:
        if sender.has_permission(ADMIN_PERMISSION):
            return True
    except Exception:  # noqa: BLE001 - gagal tertutup
        return False
    if not _is_player(sender):
        level = getattr(sender, "permission_level", None)
        try:
            return int(level) >= 2          # PermissionLevel.CONSOLE == 2
        except (TypeError, ValueError):
            return False
    return False


# ------------------------------------------------------------------ manager
class CommandManager:
    def __init__(self, actions: AdminActions, get_messages: Callable[[], dict[str, str]],
                 get_max_days: Callable[[], int], logger: Any) -> None:
        self._actions = actions
        self._messages = get_messages
        self._max_days = get_max_days
        self._log = logger

    # ---- output helpers
    def _say(self, sender: Any, text: str) -> None:
        prefix = self._messages().get("prefix", "")
        sender.send_message(f"{prefix} {text}".strip())

    def _msg(self, sender: Any, key: str, fallback: str) -> None:
        self._say(sender, self._messages().get(key, fallback))

    # ---- entry point
    def handle(self, sender: Any, args: Sequence[str]) -> bool:
        """Selalu mengembalikan True: kesalahan dilaporkan lewat pesan chat,
        bukan lewat usage bawaan Endstone."""
        try:
            tokens = tokenize(args)
        except ParseError as exc:
            self._say(sender, f"§c{exc}")
            return True
        try:
            self._route(sender, tokens)
        except Exception as exc:  # noqa: BLE001 - jangan sampai exception lolos ke server
            self._log.error(f"AdventCalendar: error saat memproses command {tokens!r}: {exc!r}")
            self._say(sender, "§cTerjadi kesalahan internal. Hubungi admin.")
        return True

    # ---- routing
    def _route(self, sender: Any, tokens: list[str]) -> None:
        if not tokens:
            return self._open(sender)
        sub = tokens[0].lower()
        if sub == "help" and len(tokens) == 1:
            return self._help(sender)
        if sub == "admin":
            if not is_admin(sender):
                return self._msg(sender, "no-permission", "§cKamu tidak punya izin untuk perintah ini.")
            return self._admin(sender, tokens[1:])
        self._msg(sender, "unknown-command", "§cPerintah tidak dikenal. Ketik /adventcalendar help")

    def _open(self, sender: Any, preview: bool = False) -> None:
        if not _is_player(sender):
            return self._say(sender, "§cPerintah ini hanya bisa dipakai oleh pemain di dalam game.")
        self._actions.open_calendar(sender, preview)

    def _help(self, sender: Any) -> None:
        for line in PLAYER_HELP:
            sender.send_message(line)
        if is_admin(sender):
            sender.send_message("§6Admin: §e/adventcalendar admin")

    # ---- admin
    def _admin(self, sender: Any, rest: list[str]) -> None:
        if not rest:
            for line in ADMIN_HELP:
                sender.send_message(line)
            return
        action = rest[0].lower()
        params = rest[1:]

        if action == "reload" and not params:
            return self._actions.admin_reload(sender)

        if action == "preview" and not params:
            return self._open(sender, preview=True)

        if action == "open":
            target = parse_player_name(params)
            if target is None:
                return self._usage(sender, "/adventcalendar admin open <player>", params)
            return self._actions.admin_open(sender, target)

        if action == "reset" and len(params) >= 2:
            last = params[-1].lower()
            target = parse_player_name(params[:-1])
            if target is None:
                return self._usage(sender, "/adventcalendar admin reset <player> <hari|all>", params)
            if last == "all":
                return self._actions.admin_reset(sender, target, None)
            day = parse_day(params[-1], self._max_days())
            if day is None:
                return self._bad_day(sender)
            return self._actions.admin_reset(sender, target, day)

        if action == "claim" and len(params) >= 2:
            target = parse_player_name(params[:-1])
            if target is None:
                return self._usage(sender, "/adventcalendar admin claim <player> <hari>", params)
            day = parse_day(params[-1], self._max_days())
            if day is None:
                return self._bad_day(sender)
            return self._actions.admin_claim(sender, target, day)

        if action in ("open", "reset", "claim", "reload", "preview"):
            usage = {
                "reload": "/adventcalendar admin reload",
                "preview": "/adventcalendar admin preview",
                "open": "/adventcalendar admin open <player>",
                "reset": "/adventcalendar admin reset <player> <hari|all>",
                "claim": "/adventcalendar admin claim <player> <hari>",
            }[action]
            return self._usage(sender, usage, params)
        self._say(sender, "§cSubcommand admin tidak dikenal. Ketik §e/adventcalendar admin")

    def _usage(self, sender: Any, usage: str, params: Sequence[str]) -> None:
        reason = "Nama pemain tidak valid atau argumen kurang/berlebih." if params else "Argumen kurang."
        self._say(sender, f"§c{reason} Pemakaian: §e{usage}")

    def _bad_day(self, sender: Any) -> None:
        self._say(sender, f"§cNomor hari tidak valid. Gunakan angka 1-{self._max_days()}.")
