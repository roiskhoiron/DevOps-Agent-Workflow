# DevOps-Agent-Workflow

Tim agen AI yang mengerjakan **tiket infrastruktur** dari **Todo sampai Ready To Review**: mengecek tiket, menulis runbook, menulis playbook Ansible, mengujinya di staging, meminta persetujuan manusia, lalu menyiapkan PR/MR.

> **Model bisa diganti, harness milik sendiri.**
> Sejak `agentic-1.0`, workflow ini punya **runtime sendiri** (`agent ...`), sebuah program Python di repo ini yang menjalankan agen tanpa Claude Code atau harness lain. Model AI dipanggil lewat API dan bisa ditukar dengan satu baris config ditambah satu adapter. Aturan kerjanya tetap ditulis sebagai spesifikasi (`agents/`, `skills/`) yang dibaca runtime sebagai konfigurasi.

**Tiga janji yang dijaga mesin, bukan sekadar aturan tertulis:**
1. **Dokumen dulu.** Runbook selalu ditulis sebelum playbook.
2. **Production tidak pernah disentuh agen.** Agen hanya menguji di staging. Yang menerapkan ke production selalu manusia atau pipeline.
3. **Manusia memegang keputusan penting.** Persetujuan per tiket, perubahan berisiko, dan Done selalu menunggu manusia.

Status: **agentic-1.0** di branch `develop`. Batasannya ditulis jujur di [docs/known-gaps.md](docs/known-gaps.md).

---

## Daftar isi
1. [Dua cara memakai](#dua-cara-memakai)
2. [Mulai cepat (runtime)](#mulai-cepat-runtime), 5 menit, tanpa API key
3. [Perintah sehari-hari](#perintah-sehari-hari)
4. [Kapan manusia diminta memutuskan](#kapan-manusia-diminta-memutuskan)
5. [Cara kerjanya](#cara-kerjanya)
6. [Istilah penting](#istilah-penting) dan [pertanyaan umum](#pertanyaan-umum)
7. [Panduan lengkap](#panduan-lengkap) dan [isi repo](#isi-repo)

---

## Dua cara memakai

| | **A. Runtime sendiri** (baru, disarankan) | **B. Lewat harness AI coding agent** (opsional) |
|---|---|---|
| Apa | Program `agent` di repo ini menjalankan seluruh alur | Skill dan agen dipasang ke Claude Code, Codex, Gemini CLI, Cursor, Copilot, atau OpenCode |
| Butuh | Python 3.11+, git, bash, jq; API key model (kecuali dry-run dengan model palsu) | Salah satu harness di atas |
| Pengaman | Kebijakan izin per peran, `guard.sh`, dan gate, semuanya ditegakkan runtime | `guard.sh` lewat hook harness (tidak semua harness mendukung) |
| Panduan | bagian di bawah dan [docs/runtime.md](docs/runtime.md) | [adapters/claude-code/README.md](adapters/claude-code/README.md) |

---

## Mulai cepat (runtime)

**1. Pasang** (sekali):
```bash
git clone https://github.com/roiskhoiron/DevOps-Agent-Workflow ~/devops-agent-workflow
cd ~/devops-agent-workflow
python3 -m venv .venv && .venv/bin/pip install -e ".[dev]"
.venv/bin/agent validate-config        # harus: "validate-config: OK — 12 peran, 11 skill, ..."
```

**2. Siapkan satu tiket** di repo infrastruktur kamu. Tanpa platform tiket pun bisa: cukup satu file.
```bash
mkdir -p ~/repo/infra/docs/tickets/OPS-1
printf '# Pasang nginx di grup web\nAC: nginx aktif di staging, idempoten.\n' > ~/repo/infra/docs/tickets/OPS-1/tiket.md
```

**3. Coba tanpa API key** (model palsu yang skenarionya tertulis, dry-run; tidak ada file yang berubah di repo kamu):
```bash
alias agent="$HOME/devops-agent-workflow/.venv/bin/agent --workspace $HOME/repo/infra"
agent --provider fake --scenario ~/devops-agent-workflow/evals/scenarios/happy-path.yaml run develop-tiket OPS-1
```
Alur berhenti di gate persetujuan pemilik DevOps, lalu menampilkan perintah untuk menyetujui atau menolak.

**4. Putuskan, lalu alur lanjut sendiri:**
```bash
agent --provider fake --scenario ~/devops-agent-workflow/evals/scenarios/happy-path.yaml approve <gate_id> --by sari --note "setuju"
agent logs <epic_id>          # apa yang dikerjakan tiap peran, token, estimasi biaya
```

**5. Pakai model sungguhan.** Set `ANTHROPIC_API_KEY` (atau login `ant auth login`), lalu jalankan tanpa `--provider fake`. Defaultnya tetap **dry-run**; tambahkan `--apply` kalau memang ingin agen menulis file dan tiket:
```bash
agent run develop-tiket OPS-1            # dry-run: tulisan hanya dipratinjau di .agent/dry-run/
agent run develop-tiket OPS-1 --apply    # sungguhan
```

---

## Perintah sehari-hari

| Kapan | Perintah | Hasilnya |
| --- | --- | --- |
| Cek konfigurasi | `agent validate-config` | Semua peran, skill, flow, dan kebijakan cocok dengan spesifikasi |
| Ada tiket baru | `agent run validate-tiket OPS-1` | Laporan kelayakan; tiket ke In Progress bila layak |
| Kerjakan tiket | `agent run develop-tiket OPS-1 [OPS-2 ...]` | Runbook, playbook, uji, ringkasan persetujuan, handoff per langkah |
| Tindak lanjut feedback | `agent run rilis-tiket OPS-1` | Feedback dibaca; merge hanya setelah "ya" |
| Siapkan rilis | `agent run branch-manager OPS-9` | Tracing, runbook production, PR rilis; berhenti sampai manusia menerapkan |
| Telusuri keluhan | `agent run audit-issue AUDIT-1` | Laporan baca-saja (isi keluhan di `docs/tickets/AUDIT-1/tiket.md`) |
| Lihat yang menunggu | `agent status` | Epic, tiket, gate tertunda |
| Putuskan gate | `agent approve <gate> --by NAMA` · `agent reject <gate> --by NAMA --note ALASAN` | Alur lanjut sendiri |
| Lanjutkan setelah crash | `agent resume <epic_id>` | Lanjut dari event terakhir, tanpa mengulang langkah yang sudah tercatat |
| Lihat jejak | `agent logs <epic_id\|run_id> [--json]` | Per langkah: peran, tool, durasi, token, biaya |
| Uji perilaku pengaman | `agent eval` | 7 skenario per peran harus lulus |

Kelima flow sesuai spesifikasi: `/validate-tiket`, `/develop-tiket`, `/rilis-tiket`, `/branch-manager`, `/audit-issue`. Skill khas DevOps yang dipakai di dalamnya: `/inventory-check`, `/write-runbook`, `/write-playbook`, `/lint-playbook`, `/playbook-check`, `/apply-staging`, `/verify-idempotent`, `/request-approval`, `/finalize-runbook`, `/verify-live`, `/read-logs`. Urutannya ada di [docs/alur-kerja.md](docs/alur-kerja.md) dan `config/runtime.yaml`.

---

## Kapan manusia diminta memutuskan

Runtime **berhenti** (gate) dan menunggu `agent approve` atau `agent reject`:

| Saat | Siapa memutuskan | Kalau ditolak |
| --- | --- | --- |
| Sebelum PR/MR ditandai siap (setiap tiket) | Pemilik DevOps | tiket dikeluarkan dengan alasanmu |
| Agen menemukan perubahan berisiko (hapus data, restart, firewall/akses) | kamu | agen diberi tahu "DITOLAK" + alasan |
| Agen gagal berulang, atau butuh jawaban | kamu (arahanmu dikirim ke percobaan berikutnya) | tiket dikeluarkan |
| Sebelum verifikasi production | kamu, setelah manusia/pipeline menerapkan | tidak ada tag |

Kolom **Done** tidak pernah dipindah agen; aturan itu ditegakkan di kode.

---

## Cara kerjanya

```mermaid
flowchart LR
  A[To Do] -->|validate-tiket| B[In Progress]
  B -->|develop-tiket| C[Ready To Review]
  C -->|manusia| D[Done]
  D -->|rilis-tiket| E[branch integrasi]
  E -->|branch-manager| F[branch production]
  F -->|manusia / pipeline| G[production]
  G -->|verifikasi baca-saja, tag| H[vX.Y.Z]
```

Di dalam `develop-tiket`, setiap langkah dikerjakan satu peran, lalu hasilnya diserahkan ke peran berikutnya (handoff):

```mermaid
flowchart LR
  S[SPV: gerbang validasi, worktree] --> C1[Coder: runbook] --> C2[Coder: playbook, lint, check mode] --> R[Reviewer] --> Q[QA: staging 2x] --> A[SPV: ringkasan persetujuan] --> G{{Gate pemilik DevOps}} --> RL[Release: PR, komentar, Ready To Review]
```

Setiap panggilan tool diperiksa dulu oleh **kebijakan izin** peran itu (deny by default: hanya tool, folder, dan perintah yang diizinkan), lalu oleh `hooks/guard.sh`. Semua kejadian dicatat di `.agent/` sebagai event log, sehingga proses yang mati bisa dilanjutkan dan setiap langkah bisa diaudit. Arsitektur lengkapnya: [docs/runtime.md](docs/runtime.md).

---

## Istilah penting

| Istilah | Penjelasan sederhana |
| --- | --- |
| **Runtime** | Program `agent` di repo ini yang menjalankan agen (pengganti harness seperti Claude Code) |
| **Harness** | Program yang menjalankan agen: membaca instruksi, memanggil model, menjalankan tool. Di sini harness-nya milik sendiri |
| **Peran / Role** | SPV, Coder, Reviewer, QA, Release, dan lainnya; aturannya di `agents/<peran>.md` |
| **Flow & langkah** | Urutan langkah sebuah perintah (`develop-tiket` punya 13 langkah); tiap langkah dikerjakan satu peran |
| **Handoff** | Serah terima hasil satu langkah ke langkah berikutnya: status, ringkasan, file yang dibaca dan dihasilkan |
| **Gate** | Titik berhenti yang hanya bisa dibuka manusia (`agent approve` / `agent reject`) |
| **Dry-run** | Mode default: agen boleh membaca dan menjalankan perintah baca saja; tulisan hanya dipratinjau di `.agent/dry-run/` |
| **Runbook** | Panduan perubahan di `docs/runbooks/`: tujuan, server terdampak, langkah, cara cek, cara membatalkan. Ditulis **sebelum** playbook |
| **Staging / production** | Staging = server uji, boleh diubah agen. Production = server sungguhan, agen hanya boleh membaca |
| **Idempoten** | Dijalankan dua kali hasilnya sama; run kedua harus `changed=0` |
| **Pemilik DevOps** | Orang yang menyetujui setiap tiket sebelum PR/MR siap direview |
| **KODE** | Kode tiket, mis. `OPS-12` |

Glosarium teknis (istilah spesifikasi ↔ nama di kode): [docs/glossary.md](docs/glossary.md).

---

## Pertanyaan umum

**Harus pakai Claude Code?**
Tidak. Runtime `agent` berjalan sendiri dan hanya memanggil model lewat API. Harness tetap bisa dipakai lewat `adapters/claude-code/` (opsional).

**Bisa pakai model atau provider lain?**
Bisa. Tulis satu adapter yang memenuhi `ModelPort`, daftarkan di composition root, lalu ganti `model.provider` di `config/runtime.yaml`. Kode lain tidak berubah. Saat ini tersedia `anthropic` dan `fake` (skenario untuk uji).

**Apakah aman dicoba di repo sungguhan?**
Default-nya dry-run: tidak ada file atau tiket yang berubah di repo kamu, dan semua catatan masuk ke `.agent/` (sudah di-`.gitignore`). Untuk production: agen tidak punya jalur ke sana (inventory production, Vault production, dan pemicu pipeline diblokir), tapi tetap **jangan simpan kunci SSH production** di mesin tempat runtime berjalan ([known gaps](docs/known-gaps.md)).

**Di mana hasil kerja agen?**
Handoff tiap langkah ada di `docs/tickets/<KODE>/handoffs/` (atau `.agent/dry-run/docs/...` saat dry-run). Runbook ada di `docs/runbooks/`. Jejak lengkapnya bisa dilihat dengan `agent logs`.

**Tiket kami ada di Jira / GitHub / GitLab.**
Runtime 1.0 baru punya platform tiket lokal (file `tiket.md`). Untuk platform sungguhan, pakai jalur harness atau tulis adapter `TicketPlatformPort` ([known gaps](docs/known-gaps.md)).

**Rahasia (password, token) aman?**
Perintah dijalankan tanpa shell dan tanpa API key di environment. Keluaran tool dan log disensor (aturan `bin/redact.sh` ditambah nilai variabel rahasia). Agen hanya memakai Vault **staging**.

---

## Panduan lengkap

| Halaman | Isinya |
| --- | --- |
| [Runtime](docs/runtime.md) | Arsitektur, cara menjalankan, cara menambah peran/tool/adapter, model izin, alur gate |
| [Known gaps](docs/known-gaps.md) | Apa yang belum dikerjakan dan alasannya |
| [Glosarium](docs/glossary.md) · [Context map](docs/context-map.md) | Bahasa domain dan batas konteks (DDD) |
| [Rencana migrasi](docs/agentic-migration-plan.md) | Audit spesifikasi, keputusan, dan log progres per phase |
| [Alur kerja](docs/alur-kerja.md) | Papan kanban, kelima flow, dan skill set-nya |
| [Documentation first](docs/documentation-first.md) | Cara menulis runbook dan menghubungkannya dengan playbook |
| [Tim agen](docs/tim-agen.md) · [Pagar keamanan](docs/pagar-keamanan.md) | Peran, larangan, dan semua yang diblokir |
| [Alat](docs/alat.md) · [Masalah umum](docs/masalah-umum.md) | Skrip `bin/`, perintah Ansible, arti pesan error |
| [Adapter harness](adapters/claude-code/README.md) | Pemasangan opsional ke Claude Code, Codex, Gemini CLI, Cursor, Copilot, OpenCode |
| [Changelog](CHANGELOG.md) | Perubahan per rilis |

## Isi repo

| Folder | Isi |
| --- | --- |
| `agents/`, `skills/` | **Spesifikasi** (sumber kebenaran): peran, skill flow, skill set, aturan bersama di `skills/_shared/` |
| `config/runtime.yaml` | Model, anggaran, urutan langkah tiap flow, kebijakan izin per peran |
| `src/agent/` | Runtime: konteks `workflow`, `execution`, `governance`, `integration`, plus CLI di `interfaces/cli` |
| `evals/` | Skenario per peran (`agent eval`) dan skenario dry-run (`evals/scenarios/`) |
| `tests_py/` · `tests/` | Tes Python runtime · tes bash untuk guard dan skrip |
| `hooks/guard.sh` | Pagar keamanan; dipakai runtime dan harness |
| `bin/` | Skrip pembantu: `lock.sh`, `runbook-check.py`, `recap-check.sh`, `redact.sh`, `risky-scan.sh`, `release-trace.sh`, `audit-mode.sh`, `housekeeping.sh` |
| `templates/` | Kerangka runbook dan ADR |
| `adapters/claude-code/` | Opsional: pemasang ke harness AI coding agent |
| `scripts/check.sh` | Semua pemeriksaan kualitas sekaligus (sama dengan CI) |

## Merawat dokumen ini
Setiap perubahan workflow, runtime, atau alat **wajib** memperbarui README atau halaman `docs/` yang sesuai di commit yang sama. `tests/readme_test.sh` gagal bila ada perintah, skrip `bin/`, atau konektor yang belum disebut; `tests_py/test_glossary.py` gagal bila istilah di kode dan glosarium tidak cocok. Sebelum commit: `bash scripts/check.sh`.
