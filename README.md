# AdventCalendar untuk Endstone (Minecraft Bedrock)

Kalender hadiah harian bertema Natal untuk **Minecraft Bedrock Dedicated Server** yang memakai
framework plugin **Endstone** (Python). Ini adalah adaptasi konsep plugin AdventCalendar Java
(24/25 hari, hadiah item atau command, klaim terlewat, batas per IP), ditulis ulang untuk API Endstone.

> **Status jujur:** kode lolos **162 unit test** dan wheel berhasil di-build, tetapi semua test berjalan
> terhadap *model palsu (fake)* dari API Endstone yang ditulis mengikuti dokumentasi resmi. Plugin ini
> **belum pernah dijalankan di server Bedrock sungguhan**. Lakukan **[daftar uji manual](#10-uji-manual-di-server-bedrock)**
> sebelum dipakai di server produksi. Item yang paling perlu dibuktikan ditandai di bagian
> [API yang dipakai](#8-api-endstone-yang-dipakai-dan-status-verifikasinya).

---

## Daftar isi

1. [Fitur](#1-fitur)
2. [Persyaratan](#2-persyaratan)
3. [Instalasi](#3-instalasi)
4. [Konfigurasi `config.toml`](#4-konfigurasi-configtoml)
5. [Mengatur hadiah](#5-mengatur-hadiah)
6. [Command dan permission](#6-command-dan-permission)
7. [Cara kerja, keamanan, dan penanganan kegagalan](#7-cara-kerja-keamanan-dan-penanganan-kegagalan)
8. [API Endstone yang dipakai dan status verifikasinya](#8-api-endstone-yang-dipakai-dan-status-verifikasinya)
9. [Perbedaan dengan plugin Java](#9-perbedaan-dengan-plugin-java)
10. [Uji manual di server Bedrock](#10-uji-manual-di-server-bedrock)
11. [Database, backup, dan pemeliharaan](#11-database-backup-dan-pemeliharaan)
12. [Pengembangan](#12-pengembangan)
13. [Pemecahan masalah](#13-pemecahan-masalah)

---

## 1. Fitur

- Mode kalender **24 atau 25 hari**, bulan dan tahun dapat diatur (default Desember), zona waktu dapat diatur
  (default `Asia/Jakarta`).
- Hadiah hari ke-N terbuka pada tanggal N. Hari yang belum terbuka tidak bisa diklaim.
- **Klaim hari terlewat** opsional: `0` = tidak boleh, `N` = sampai N hari ke belakang **dihitung dari hari ini**,
  `-1` = tanpa batas.
- Dua jenis hadiah: **item** (jumlah, nama, lore, enchantment) dan **command** (dijalankan oleh console server).
- GUI kalender memakai **Form API** Endstone: satu tombol per hari dengan nomor, nama hadiah, dan status
  (Tersedia / Terlewat / Sudah diklaim / Kedaluwarsa / Belum tersedia).
- Penyimpanan **SQLite** (WAL), klaim atomik dua fase, tahan restart dan crash.
- Batas klaim per **alamat IP** (disimpan sebagai hash ber-salt, bukan IP mentah).
- Notifikasi saat pemain masuk jika belum mengklaim hadiah hari ini.
- Command admin: `reload`, `open`, `reset`, `claim`, `preview`.
- Semua validasi dilakukan **di server**; form hanya meminta, tidak pernah memutuskan.

## 2. Persyaratan

| Komponen | Keterangan |
|---|---|
| Server | Minecraft Bedrock Dedicated Server dengan **Endstone**, `api_version = "0.11"` |
| Python | `requires-python >= 3.10` (mengikuti Python yang dipakai Endstone) |
| Dependensi | Hanya stdlib. Di **Windows** dibutuhkan paket `tzdata` (otomatis dideklarasikan di metadata paket) |
| Resource pack / mod | **Tidak** diperlukan |

Jika di Windows muncul error `zona waktu tidak dikenal`, pasang manual di Python yang menjalankan
Endstone: `pip install tzdata`.

## 3. Instalasi

### a. Pakai wheel yang sudah dibangun

File: `dist/endstone_advent_calendar-0.1.0-py3-none-any.whl`.

1. Salin file `.whl` ke folder **`plugins/`** server Endstone Anda.
2. Jalankan server. Plugin membuat `config.toml` dan `advent_calendar.db` di **folder data plugin**
   (ditentukan Endstone; lokasi tepatnya mengikuti versi Endstone Anda, cari file `config.toml`
   yang baru muncul).
3. Periksa log console: harus ada baris
   `AdventCalendar aktif | bulan=12 ... reward=24/24 ...`.
4. Edit `config.toml`, lalu `/adventcalendar admin reload`.

### b. Bangun sendiri dari source

```bash
pip install build          # atau: pip install hatchling
cd AdventCalendar
python -m build --wheel    # hasil: dist/*.whl
# alternatif: pip wheel . --no-deps -w dist
```

`config.toml` bawaan ikut terkemas di dalam paket dan disalin ke folder data saat pertama kali plugin aktif
(`save_default_config`). File yang sudah ada **tidak** ditimpa.

## 4. Konfigurasi `config.toml`

> Endstone memakai **TOML** untuk konfigurasi plugin (bukan YAML). Struktur dan opsinya setara dengan contoh
> `config.yml` pada spesifikasi.

### `[calendar]`

| Kunci | Default | Arti |
|---|---|---|
| `year` | `0` | `0` = tahun berjalan. Isi mis. `2026` untuk mengunci tahun (lihat catatan di bawah) |
| `month` | `12` | Bulan kalender (1–12). Kalender tidak bisa dibuka sebelum tanggal 1 bulan ini |
| `timezone` | `"Asia/Jakarta"` | Nama zona waktu IANA. **Semua** tanggal dihitung di zona ini |
| `days` | `24` | `24` atau `25` |
| `allow-expired-claims` | `0` | `0` = hanya hari ini · `N` = hingga N hari ke belakang dari hari ini · `-1` = tanpa batas |
| `max-claims-per-ip` | `3` | `-1` = nonaktif · `>= 1` = batas (lihat `ip-limit-scope`) |
| `ip-limit-scope` | `"day"` | `"day"`: maks N akun per IP untuk hadiah hari yang sama · `"period"`: maks N akun per IP untuk seluruh kalender · `"total"`: maks N total klaim per IP pada kalender |
| `ip-limit-ignored-addresses` | `["127.0.0.1","::1","localhost"]` | Alamat yang dianggap "IP tidak tersedia" sehingga batas IP tidak berlaku |

**Contoh `allow-expired-claims = 3`:** hari ini tanggal 20 → hari 17, 18, 19, 20 boleh diklaim; hari 16 kedaluwarsa.

**Catatan `year = 0`:** kalender mengikuti tahun berjalan. Pada 1 Januari tahun berikutnya, kalender Desember tahun
lalu **tidak lagi** aktif (kalender baru "belum aktif"). Jika Anda ingin hadiah yang terlewat masih bisa diklaim di
Januari, isi `year` secara eksplisit (mis. `year = 2026`) dan `allow-expired-claims = -1`.

### `[settings]`

| Kunci | Default | Arti |
|---|---|---|
| `notify-on-join` | `true` | Ingatkan pemain yang belum mengklaim hadiah hari ini (sekitar 3 detik setelah masuk) |
| `display-numbers-on-gifts` | `true` | Tampilkan awalan `[N]` pada tombol kalender |

### `[messages]`

Semua pesan dapat diubah. Placeholder: `%player%`, `%day%`, `%prefix%`. Kode warna `§` didukung.
Kunci: `prefix`, `claim-success`, `already-claimed`, `not-unlocked`, `expired`, `calendar-not-active`,
`inventory-full`, `ip-limit-reached`, `join-reminder`, `no-permission`, `unknown-command`, `no-reward`,
`reward-failed`, `reward-partial`, `claim-in-progress`, `invalid-day`, `database-error`.
Kunci yang hilang memakai nilai bawaan.

### Validasi

Saat plugin aktif dan saat reload, konfigurasi divalidasi. Kebijakannya agar server tidak crash:

| Masalah | Akibat |
|---|---|
| Nilai global tidak valid (bulan 13, `days = 30`, zona waktu salah, jumlah negatif, ...) | Memakai nilai default + **ERROR** di console |
| Reward tidak lengkap / identifier item salah / ditolak server | Reward **hari itu saja** dinonaktifkan + ERROR |
| Reward untuk hari di luar `days` | Diabaikan + WARNING |
| Hari tanpa reward valid | WARNING; hari itu tidak bisa diklaim (tampil "Belum diatur") |
| `config.toml` rusak saat startup | Plugin tetap hidup tanpa reward + ERROR; perbaiki lalu reload |
| `config.toml` rusak saat reload | Konfigurasi lama tetap dipakai; admin diberi tahu |

## 5. Mengatur hadiah

Satu tabel `[rewards.<hari>]` per hari. Nama hadiah di GUI diambil dari `name` (opsional); jika kosong,
dibuat otomatis dari item (mis. `10x Diamond`).

### Hadiah item

```toml
[rewards.1]
type = "item"

[[rewards.1.items]]
identifier = "minecraft:diamond"   # ID item Bedrock; tanpa namespace dianggap minecraft:
amount = 10                        # 1 - 2304; jumlah di atas batas stack otomatis dipecah
name = "§bBerlian Natal"           # opsional
lore = ["§7Advent Calendar - Hari 1"]   # opsional

[[rewards.1.items]]                # boleh lebih dari satu item per hari
identifier = "minecraft:diamond_sword"
amount = 1
enchantments = { "minecraft:sharpness" = 3, "minecraft:unbreaking" = 2 }   # opsional
```

- Jika **inventory tidak muat**, semua item yang sudah masuk **ditarik kembali** dan klaim **tidak** dicatat;
  pemain bisa mencoba lagi setelah mengosongkan inventory.
- ID item/enchantment diuji ("dry-run") saat plugin aktif; yang ditolak server akan dilaporkan di console dan
  hanya hari itu yang dinonaktifkan.

### Hadiah command

```toml
[rewards.2]
type = "command"
name = "16 Emerald"                # nama di GUI (isi command TIDAK pernah ditampilkan ke pemain)
commands = [
  "give \"%player%\" minecraft:emerald 16",
  "say %prefix% %player% mengambil hadiah hari %day%!",
]
```

- Command dijalankan oleh **console server** (`server.command_sender`), **bukan** oleh pemain.
- Placeholder: `%player%`, `%day%`, `%prefix%`.
- **Selalu tulis `"%player%"` dengan tanda kutip.** Nama pemain Bedrock dapat mengandung spasi.
  Validator memberi peringatan jika tidak dikutip.
- Nama pemain hanya disisipkan jika hanya berisi huruf, angka, spasi, `_`, `.`, `-`. Nama lain → hadiah ditolak
  dan dicatat di log (mencegah injeksi command).
- Awalan `/` pada command dibuang otomatis. Command multi-baris ditolak.

### Kegagalan hadiah

| Situasi | Hasil | Klaim dicatat? |
|---|---|---|
| Semua berhasil | `OK` | Ya |
| Inventory penuh (item di-rollback) | `INVENTORY_FULL` | **Tidak**, boleh coba lagi |
| Command **pertama** gagal / error | `FAILED` (tidak ada efek) | **Tidak**, boleh coba lagi |
| Command ke-2 dst. gagal (sebelumnya sudah jalan) | `PARTIAL` | **Ya** (mencegah hadiah ganda) + log ERROR |
| Rollback item tidak tuntas | `PARTIAL` | **Ya** + log CRITICAL |

Untuk `PARTIAL`, admin menindaklanjuti manual (perbaiki command, lalu `reset` dan `claim` ulang jika perlu).
Keterbatasan: nilai balik `dispatch_command` hanya menandakan command ditemukan/dijalankan; kegagalan *di dalam*
game (mis. selector tanpa target) belum tentu terdeteksi.

## 6. Command dan permission

### Pemain

| Command | Fungsi |
|---|---|
| `/adventcalendar` | Buka kalender |
| `/adventcalendar help` | Bantuan |

### Admin

| Command | Fungsi |
|---|---|
| `/adventcalendar admin` | Bantuan admin |
| `/adventcalendar admin reload` | Muat ulang `config.toml` (data pemain tidak berubah) |
| `/adventcalendar admin open <player>` | Buka kalender untuk pemain **online** (pemain diberi pesan bahwa admin membukanya) |
| `/adventcalendar admin reset <player> <hari>` | Reset klaim satu hari (kalender aktif) |
| `/adventcalendar admin reset <player> all` | Reset semua klaim kalender aktif |
| `/adventcalendar admin claim <player> <hari>` | Beri hadiah lewat mekanisme klaim yang sama, **melewati cek tanggal & batas IP** tetapi **tidak** melewati "sudah diklaim". Pemain harus online |
| `/adventcalendar admin preview` | Lihat kalender tanpa memberi hadiah (hanya pemain; bisa dibuka sebelum bulan kalender) |

Catatan:

- Nama dengan spasi boleh dikutip atau tidak: `admin reset "Alex 7" 5` dan `admin reset Alex 7 5` sama.
- `reset` bisa untuk pemain **offline** selama pemain itu pernah masuk sejak plugin dipasang (nama dicatat saat join).
- Selector (`@a`, `@p`, ...) **tidak** didukung; tulis nama pemain.
- Nomor hari hanya angka ASCII `1..days`. Pemain biasa tidak punya parameter hari sama sekali.
- Subcommand tidak punya autocomplete di klien (satu usage `[args: message]`); gunakan `help`.
- Console boleh menjalankan semua command admin kecuali `preview` (butuh pemain).

### Permission

| Node | Default | Fungsi |
|---|---|---|
| `adventcalendar.command` | semua pemain | Memakai `/adventcalendar` |
| `adventcalendar.admin` | `op` | Semua subcommand `admin` |

Izin admin diperiksa **di server** (`has_permission`) sebelum argumen admin dibaca; pemain tanpa izin hanya
menerima pesan `no-permission`. Jika pengecekan gagal/error, akses **ditolak**. Untuk memberi izin pada non-OP,
gunakan sistem permission yang Anda pakai di server (mis. plugin permission) untuk node `adventcalendar.admin`.

## 7. Cara kerja, keamanan, dan penanganan kegagalan

**Alur klaim (semua di thread server, database di thread worker):**

1. Pemain memilih hari di form → `claim` dipanggil. Form **tidak** menentukan apa pun.
2. Baca hari yang sudah diklaim → validasi tanggal, batas klaim terlewat, ada/tidaknya reward.
3. `begin_claim` (transaksi `BEGIN IMMEDIATE`): menolak jika sudah diklaim/sedang diproses/batas IP tercapai;
   jika lolos, menyimpan baris **`pending`**.
4. Hadiah diberikan.
5. Berhasil (atau `PARTIAL`) → `commit_claim`; gagal → `cancel_claim` (baris dihapus).

**Pencegah klaim ganda (berlapis):** satu thread worker yang serial; transaksi `BEGIN IMMEDIATE`;
`UNIQUE(uuid, year, month, day)`; status `pending` memblokir klik ganda. Diuji dengan 12 koneksi paralel
(tepat satu menang) dan 5 klik dalam satu tick (satu hadiah).

**Crash di tengah klaim:** baris `pending` yang tersisa diubah menjadi `claimed` saat startup (lebih baik pemain
meminta admin `reset` daripada hadiah ganda) dan dicatat di log sebagai WARNING lengkap dengan pemain dan harinya.

**Waktu:** tanggal dihitung dari waktu UTC yang dikonversi ke zona kalender, sehingga mengganti zona waktu OS
tidak menggeser hari. *Keterbatasan:* jika admin host **memajukan jam sistem**, hari berikutnya terbuka lebih
awal (tidak bisa dideteksi aman tanpa sumber waktu eksternal); hadiah ganda tetap mustahil karena `UNIQUE`.

**Keselamatan objek pemain:** callback async tidak menyimpan objek `Player`; pemain dicari ulang lewat UUID.
Jika pemain sudah keluar sebelum hadiah diberikan, klaim dibatalkan.

**Privasi IP:** IP mentah tidak disimpan; yang tersimpan HMAC-SHA256 dengan salt acak per database.
Ini *pseudonimisasi*, bukan anonimisasi penuh: ruang IPv4 kecil sehingga pemegang database **dan** salt dapat
menebak balik. Pemain yang `address`-nya kosong atau termasuk `ip-limit-ignored-addresses` **tidak** dikenai
batas IP (peringatan dicatat sekali).

**Server di belakang tunnel/proxy** (mis. playit.gg): semua pemain bisa tampak berasal dari satu IP. Tambahkan
alamat tersebut ke `ip-limit-ignored-addresses` atau set `max-claims-per-ip = -1`, jika tidak batas IP akan
memblokir pemain yang sah.

## 8. API Endstone yang dipakai dan status verifikasinya

Sumber: dokumentasi resmi `endstone.dev/latest` (Plugin, Server, Player, Inventory, Permissions, Scheduler, Misc,
tutorial *Register commands / Register event listeners / Schedule tasks*) yang dibaca selama pengembangan.
**"Terdokumentasi"** berarti nama dan signature cocok dengan dokumentasi; **bukan** bukti bahwa perilakunya
sudah diuji di server.

| API | Dipakai untuk | Status |
|---|---|---|
| `Plugin`: `api_version`, `prefix`, `commands`, `permissions`, `on_enable`, `on_disable`, `logger`, `server`, `data_folder`, `config`, `reload_config()`, `save_default_config()`, `register_events()` | Siklus hidup, konfigurasi TOML | Terdokumentasi |
| Entry point `[project.entry-points."endstone"]` + paket `.whl` di `plugins/` | Pemuatan plugin | Terdokumentasi (template resmi) |
| `on_command(sender, command, args)`, definisi `commands` (`description`, `usages`, `permissions`), tipe argumen `message` | Command | Terdokumentasi (tutorial) |
| `permissions` dengan `default: True` / `"op"` | Izin | Terdokumentasi (tutorial) |
| `Permissible.has_permission(name)`, `permission_level` | Otorisasi admin & console | Terdokumentasi |
| `@event_handler`, `PlayerJoinEvent.player` | Pencatatan nama & pengingat | Terdokumentasi (tutorial) |
| `server.scheduler.run_task(plugin, fn, delay=, period=)` | Drain database tiap tick; pengingat tertunda | Terdokumentasi (tutorial). Perilaku `period=0` sebagai sekali-jalan **perlu dibuktikan** |
| `server.online_players`, `server.dispatch_command(sender, line)`, `server.command_sender` | Mencari pemain, menjalankan reward command | Terdokumentasi |
| `Player`: `name`, `unique_id`, `address.hostname`, `inventory`, `send_form()`, `send_message()` | Identitas, IP, hadiah, form | Terdokumentasi. Isi `address.hostname` di Bedrock **perlu dibuktikan** |
| `endstone.form.ActionForm(title=, content=)`, `add_button(text, icon, on_click)` | GUI | Terdokumentasi (tutorial) |
| `ItemStack(type, amount)`, `ItemType.get()`, `ItemType.max_stack_size`, `ItemStack.item_meta`, `set_item_meta()`, `ItemMeta.display_name/lore`, `ItemMeta.add_enchant(id, level, force)`, `Inventory.add_item()/remove_item()` | Hadiah item | Terdokumentasi. Hasil `ItemType.get()` untuk ID tak dikenal **perlu dibuktikan** |
| Format ID enchantment `minecraft:sharpness` | Enchantment | **Bukti tidak langsung** (plugin pihak ketiga); dry-run saat startup akan melaporkan jika ditolak |
| `server.plugin_manager.disable_plugin(plugin)` | Menonaktifkan plugin bila DB gagal dibuka | `PluginManager.disable_plugin` terdokumentasi; akses lewat `server.plugin_manager` dari contoh pihak ketiga |
| `server.item_factory.get_item_meta()` | Cadangan bila `item_meta` kosong | `ItemFactory.get_item_meta` terdokumentasi; akses lewat `server.item_factory` **tidak diverifikasi** (hanya jalur cadangan) |
| `task.cancel()` | Menghentikan task periodik saat disable | Dibungkus try/except; Endstone juga menghentikan task plugin saat disable |

Python stdlib: `sqlite3`, `zoneinfo`, `threading`, `queue`, `hmac`, `hashlib`, `ipaddress`.

## 9. Perbedaan dengan plugin Java

Perbandingan ini berdasarkan spesifikasi proyek, bukan pembacaan kode plugin Java aslinya.

| Aspek | Plugin Java | Versi Endstone ini |
|---|---|---|
| GUI | Inventory chest dengan slot | **Form Bedrock**: daftar vertikal tombol (Form API tidak punya slot/grid inventory). Tidak ada ikon item pada tombol |
| Konfigurasi | `config.yml` | `config.toml` (format konfigurasi bawaan Endstone) |
| Autocomplete subcommand | Ada (Bukkit) | Tidak ada (usage tunggal `[args: message]`); pakai `help` |
| Konfirmasi klaim | — | Layar detail hari dengan tombol "Ambil Hadiah" (ActionForm dua tombol) |
| Penyimpanan | — | SQLite wajib (WAL), klaim atomik dua fase |
| Batas IP | Alamat IP pemain | Bergantung pada `player.address`; tidak tersedia/diabaikan → batas tidak berlaku |
| Placeholder reward | Mengikuti plugin Java | `%player%`, `%day%`, `%prefix%` saja |
| Dependensi plugin lain | Mungkin ada | Tidak ada |

Fitur lain di plugin Java 1.5.6 yang tidak tercantum dalam spesifikasi tidak diimplementasikan.

## 10. Uji manual di server Bedrock

Lakukan berurutan di server **uji**. Untuk mensimulasikan Desember di bulan lain, ubah `month` ke bulan berjalan
dan `allow-expired-claims = -1` di `config.toml`, lalu `admin reload`.

**A. Startup**
1. Pasang wheel, jalankan server. ✔ Log: `AdventCalendar aktif | ... reward=24/24`; tidak ada ERROR.
2. ✔ `config.toml` dan `advent_calendar.db` terbentuk.
3. Jika ada ERROR `item tidak dikenal` untuk item yang seharusnya valid → catat ID-nya (periksa penulisan ID Bedrock).
4. Tambahkan enchantment pada satu reward, reload. ✔ Tidak ada error `enchantment ditolak`. Jika ada, format ID
   enchantment perlu disesuaikan.

**B. Command dan izin**
5. Sebagai pemain biasa: `/adventcalendar` → form terbuka. `/adventcalendar help` → bantuan.
6. Sebagai pemain biasa: `/adventcalendar admin reload` → hanya pesan "tidak punya izin".
7. Sebagai OP/console: `/adventcalendar admin` → bantuan admin. Coba nama dengan spasi, dengan dan tanpa kutip.
8. ✔ Argumen `message` benar-benar menerima seluruh sisa baris (jika subcommand tidak dikenali, catat perilaku `args`).

**C. Klaim item**
9. Buka kalender, pilih hari hari ini → layar detail → **Ambil Hadiah**. ✔ Item masuk, pesan sukses, status jadi "Sudah diklaim".
10. Klaim lagi → ✔ ditolak, tidak ada item tambahan.
11. **Penuhi inventory**, klaim hari lain → ✔ pesan inventory penuh, tidak tercatat; kosongkan lalu klaim lagi → berhasil.
12. ✔ **Item tidak masuk ke slot armor** (mis. hadiah berlian saat slot helm kosong). *(`PlayerInventory` mencakup slot armor;
    jika item terpasang di slot armor, laporkan.)*
13. Hadiah dengan `name`/`lore` → ✔ tampil di item.

**D. Klaim command**
14. Klaim hari bertipe command → ✔ command berjalan, pesan `say` muncul, nama pemain yang mengandung spasi tampil benar.
15. Ubah satu command menjadi salah (`bukan_command`) lalu klaim → ✔ gagal, tidak tercatat; command kedua yang salah → `PARTIAL`.

**E. Tanggal**
16. Klik hari yang belum tiba → ✔ tidak ada tombol Ambil Hadiah; klaim paksa tak mungkin dari GUI.
17. `allow-expired-claims`: uji `0`, `3`, `-1` → ✔ sesuai aturan hari ini.
18. Ubah `month` ke bulan depan → ✔ "Kalender belum aktif".

**F. Batas IP**
19. Dua akun dari satu jaringan, `max-claims-per-ip = 1` → ✔ akun kedua ditolak **hanya jika** IP asli terbaca.
    Jika server di belakang tunnel dan limit tidak bekerja/menghalangi semua orang, atur `ip-limit-ignored-addresses`.
20. Periksa log: ada WARNING `IP pemain tidak tersedia` bila `address` kosong.

**G. Admin**
21. `admin claim <player> <hari>` hari yang terkunci → ✔ hadiah diberikan; ulang → "sudah diklaim".
22. `admin reset <player> <hari>` dan `all` → ✔ bisa klaim lagi. Uji pemain offline.
23. `admin open <player>` → ✔ pemain mendapat pesan dan form terbuka.
24. `admin preview` → ✔ banner PREVIEW, tidak ada tombol klaim.

**H. Stabilitas**
25. Masuk server saat belum klaim → ✔ pengingat muncul (sekitar 3 detik). Jika tidak tampil, pesan saat join
    kemungkinan hilang; naikkan jeda di `claim_service.py` (`self._later(remind, 60)`).
26. Restart server → ✔ klaim tetap tersimpan, tidak ada hadiah ganda.
27. Matikan server (`stop`) saat klaim berlangsung → ✔ tidak ada error di log; saat naik lagi tidak ada WARNING `pending`.
28. Edit `config.toml` jadi rusak (`[[[`) → `admin reload` → ✔ konfigurasi lama tetap dipakai; server tetap hidup.

## 11. Database, backup, dan pemeliharaan

File `advent_calendar.db` (+ `-wal`/`-shm` saat server berjalan) di folder data plugin.

| Tabel | Isi |
|---|---|
| `claims` | `uuid`, `player_name`, `year`, `month`, `day`, `status` (`pending`/`claimed`), `claim_date`, `claimed_at` (epoch UTC), `ip_hash`; `UNIQUE(uuid, year, month, day)` |
| `players` | `uuid`, `name`, `last_seen` (untuk reset pemain offline) |
| `meta` | `schema_version`, `ip_salt` |

- **Backup:** hentikan server lalu salin `advent_calendar.db` **beserta** `-wal` dan `-shm` jika ada; atau gunakan
  `sqlite3 advent_calendar.db ".backup backup.db"`.
- **Melihat klaim:** `sqlite3 advent_calendar.db "SELECT player_name, day, status, claim_date FROM claims ORDER BY claimed_at DESC LIMIT 20;"`
- **Reset total kalender:** hentikan server dan hapus baris/berkas database (data pemain hilang permanen).
- Database dari versi plugin yang lebih baru ditolak (`schema_version` lebih tinggi).

## 12. Pengembangan

```
AdventCalendar/
├── pyproject.toml
├── README.md
├── dist/                      # wheel hasil build
├── src/endstone_advent_calendar/
│   ├── __init__.py            # ekspor AdventCalendarPlugin (entry point)
│   ├── plugin.py              # perakit, siklus hidup, event, command
│   ├── claim_service.py       # alur klaim, aksi admin, pengingat join
│   ├── calendar_manager.py    # tanggal, zona waktu, status hari, aturan klaim
│   ├── reward_manager.py      # pemberian item/command, rollback
│   ├── database.py            # SQLite + worker thread async
│   ├── form_manager.py        # GUI ActionForm
│   ├── command_manager.py     # definisi, parser, otorisasi command
│   ├── config_validator.py    # validasi config.toml
│   ├── utils.py               # placeholder, IP, zona waktu, tanggal
│   └── config.toml            # konfigurasi bawaan (dikemas ke wheel)
└── tests/                     # 162 unit test + model palsu API Endstone
```

Struktur memakai layout `src/` yang dibutuhkan entry point Endstone (bukan pola plugin Bukkit/Paper).

```bash
python -m unittest discover -s tests     # dari folder AdventCalendar
```

Test berjalan tanpa server karena modul `endstone` di-stub di `tests/conftest.py` dan `tests/fakes.py`.
Model palsu meniru semantik yang **terdokumentasi**; lolosnya test bukan pengganti uji di server (bagian 10).

## 13. Pemecahan masalah

| Gejala | Kemungkinan penyebab / solusi |
|---|---|
| `Kalender belum aktif` | `month`/`year` di config belum tercapai menurut zona waktu kalender; cek `timezone` |
| Semua hari "Belum diatur" | Reward tidak valid/hilang; baca ERROR/WARNING `[config]` di console |
| `zona waktu tidak dikenal` | Zona salah ketik, atau di Windows `pip install tzdata` |
| `item tidak dikenal: ...` | Identifier item salah atau tidak ada di versi Bedrock server Anda |
| Semua pemain kena `batas klaim IP` | Server di belakang tunnel/proxy; isi `ip-limit-ignored-addresses` atau `max-claims-per-ip = -1` |
| Pemain bilang tidak menerima hadiah setelah crash | Lihat WARNING `Klaim 'pending' sisa crash`; `admin reset` lalu `admin claim` |
| Log CRITICAL `operasi database ... GAGAL` | Disk penuh/izin file; periksa folder data. Baris klaim bisa tertahan → `admin reset` |
| Admin tidak bisa memakai command admin | Beri node `adventcalendar.admin`, atau jadikan OP |

---

Lisensi: MIT (dideklarasikan di `pyproject.toml`; tambahkan berkas `LICENSE` bila plugin dipublikasikan).
