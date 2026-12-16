#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Сборка SQLite-базы VGAP R-LIST из архива срезов.

Скрипт читает архивы ``RLIST*.ARJ/RAR`` из каталога-источника, использует уже
распакованные файлы из ``extracted/<lowername>/`` (или распаковывает их при
отсутствии), разбирает R-LIST / N-LIST / FAMEHALL / HISTORY (кодировка CP866)
и складывает всё в SQLite с сохранением привязки к срезу (версии).

Запуск из любого каталога::

    python3 build_db.py
    python3 build_db.py --source /path/to/src --out /tmp/rlist.db

Только стандартная библиотека Python 3.10+.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import sqlite3
import subprocess
import sys
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path

WS = Path(__file__).resolve().parent

# --------------------------------------------------------------------------
# Схема БД
# --------------------------------------------------------------------------

SCHEMA = """
PRAGMA foreign_keys = ON;

CREATE TABLE snapshots (
  id INTEGER PRIMARY KEY,
  version INTEGER NOT NULL UNIQUE,
  snapshot_date TEXT NOT NULL,
  snapshot_ts TEXT NOT NULL,
  archive_ts TEXT,
  source_archive TEXT NOT NULL,
  date_note TEXT,
  rlist_count INTEGER NOT NULL DEFAULT 0,
  famehall_count INTEGER NOT NULL DEFAULT 0,
  nlist_count INTEGER NOT NULL DEFAULT 0,
  history_games_count INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE persons (
  id INTEGER PRIMARY KEY,
  person_key TEXT NOT NULL UNIQUE,
  name_norm TEXT NOT NULL,
  display_name TEXT NOT NULL,
  distinguisher TEXT
);

CREATE TABLE rlist_entries (
  id INTEGER PRIMARY KEY,
  snapshot_id INTEGER NOT NULL REFERENCES snapshots(id),
  rank INTEGER NOT NULL,
  name TEXT NOT NULL,
  name_norm TEXT NOT NULL,
  person_id INTEGER NOT NULL REFERENCES persons(id),
  address TEXT NOT NULL,
  games INTEGER NOT NULL,
  rating INTEGER NOT NULL,
  flag TEXT NOT NULL DEFAULT '',
  UNIQUE(snapshot_id, rank)
);

CREATE TABLE famehall_entries (
  id INTEGER PRIMARY KEY,
  snapshot_id INTEGER NOT NULL REFERENCES snapshots(id),
  rank INTEGER NOT NULL,
  name TEXT NOT NULL,
  name_norm TEXT NOT NULL,
  person_id INTEGER NOT NULL REFERENCES persons(id),
  address TEXT NOT NULL,
  games INTEGER NOT NULL,
  rating INTEGER NOT NULL,
  last_game TEXT,
  last_game_year INTEGER,
  last_game_month INTEGER,
  UNIQUE(snapshot_id, rank)
);

CREATE TABLE nlist_entries (
  id INTEGER PRIMARY KEY,
  snapshot_id INTEGER NOT NULL REFERENCES snapshots(id),
  rank INTEGER NOT NULL,
  name TEXT NOT NULL,
  name_norm TEXT NOT NULL,
  person_id INTEGER NOT NULL REFERENCES persons(id),
  address TEXT NOT NULL,
  games INTEGER NOT NULL,
  rating INTEGER NOT NULL,
  flag TEXT NOT NULL DEFAULT '',
  UNIQUE(snapshot_id, rank)
);

CREATE TABLE history_games (
  id INTEGER PRIMARY KEY,
  snapshot_id INTEGER NOT NULL REFERENCES snapshots(id),
  game_no INTEGER NOT NULL,
  game_master TEXT,
  game_id TEXT,
  finished_date TEXT,
  finished_date_iso TEXT,
  avg_rating REAL,
  UNIQUE(snapshot_id, game_no)
);

CREATE TABLE history_entries (
  id INTEGER PRIMARY KEY,
  snapshot_id INTEGER NOT NULL REFERENCES snapshots(id),
  game_no INTEGER NOT NULL,
  player_order INTEGER NOT NULL,
  player_name TEXT NOT NULL,
  name_norm TEXT NOT NULL,
  person_id INTEGER,
  old_rating INTEGER NOT NULL,
  game_rating INTEGER NOT NULL,
  new_rating INTEGER NOT NULL
);

CREATE INDEX idx_rlist_snapshot ON rlist_entries(snapshot_id);
CREATE INDEX idx_rlist_person ON rlist_entries(person_id);
CREATE INDEX idx_rlist_name ON rlist_entries(name_norm);
CREATE INDEX idx_famehall_snapshot ON famehall_entries(snapshot_id);
CREATE INDEX idx_famehall_person ON famehall_entries(person_id);
CREATE INDEX idx_famehall_name ON famehall_entries(name_norm);
CREATE INDEX idx_nlist_snapshot ON nlist_entries(snapshot_id);
CREATE INDEX idx_nlist_person ON nlist_entries(person_id);
CREATE INDEX idx_history_games_snapshot ON history_games(snapshot_id);
CREATE INDEX idx_history_entries_snapshot ON history_entries(snapshot_id);
CREATE INDEX idx_history_entries_person ON history_entries(person_id);
CREATE INDEX idx_history_entries_name ON history_entries(name_norm);
CREATE INDEX idx_persons_name ON persons(name_norm);
"""

ARCHIVE_RE = re.compile(r"^rlist(\d+)\.(arj|rar)$", re.IGNORECASE)
DUPLICATE_RE = re.compile(r"^rlist\.(arj|rar)$", re.IGNORECASE)
ROW_RE = re.compile(r"^║\s*(\d+)\s*[║│]")
GAME_NO_RE = re.compile(r"^Партия номер\s*:\s*(\d+)")
INT_PREFIX_RE = re.compile(r"\s*(-?\d+)")
LAST_GAME_RE = re.compile(r"^(\d{4})\.(\d{1,2})$")
FINISHED_RE = re.compile(r"^(\d{1,2})\.(\d{1,2})\.(\d{4})$")

# Версия 130: во внутренней дате архива опечатка года (1999 вместо 2000).
DATE_FIXES = {
    130: {
        "snapshot_date": "2000-05-26",
        "snapshot_ts": "2000-05-26T04:09:36",
        "date_note": (
            "Внутренняя дата архива 1999-05-26 04:09:36 содержит опечатку года: "
            "соседние срезы 129 = 2000-04-25 и 133 = 2000-07-31, а HISTORY 130 "
            "содержит партию, закончившуюся 30.4.2000. Исправлено на 2000-05-26; "
            "исходная дата сохранена в archive_ts."
        ),
    }
}


# Файлы, которые дополнительно сохраняются в UTF-8 в decoded/<lowername>/
DECODED_NAMES = ("R-LIST", "FAMEHALL", "HISTORY", "N-LIST", "R-POLICY.TXT")


# --------------------------------------------------------------------------
# Утилиты
# --------------------------------------------------------------------------

def clean_ctrl(text: str) -> str:
    """Управляющие символы (<32, кроме tab) -> пробел."""
    return "".join(" " if (ord(ch) < 32 and ch != "\t") else ch for ch in text)


def has_ctrl(text: str) -> bool:
    return any(ord(ch) < 32 and ch != "\t" for ch in text)


def read_cp866(path: Path) -> list[str]:
    """Прочитать файл в CP866 и разбить ТОЛЬКО по \\r\\n / \\n.

    ``str.splitlines`` использовать нельзя: в данных встречается \\x0c,
    который он считает переводом строки.
    """
    data = path.read_bytes()
    text = data.decode("cp866", errors="replace")
    return text.replace("\r\n", "\n").split("\n")


def norm_name(name: str) -> str:
    return " ".join(name.lower().split())


def parse_int_prefix(cell: str):
    m = INT_PREFIX_RE.match(cell)
    if not m:
        return None, cell.strip()
    return int(m.group(1)), cell.strip()[m.end():].strip()


def find_file(directory: Path, name: str) -> Path | None:
    """Найти файл по имени: сначала точно, затем без учёта регистра."""
    exact = directory / name
    if exact.exists():
        return exact
    low = name.lower()
    if directory.is_dir():
        for entry in directory.iterdir():
            if entry.name.lower() == low:
                return entry
    return None


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


# --------------------------------------------------------------------------
# Архивы
# --------------------------------------------------------------------------

def archive_rlist_timestamp(archive: Path) -> tuple[str | None, str | None]:
    """Вернуть (Modified файла R-LIST, Created архива) через ``7z l -slt``."""
    proc = subprocess.run(
        ["7z", "l", "-slt", str(archive)],
        capture_output=True, text=True, check=True,
    )
    out = proc.stdout
    created = None
    m = re.search(r"^Created = (.+)$", out, re.M)
    if m:
        created = m.group(1).strip()
    rlist_modified = None
    for block in re.split(r"\n\s*\n", out):
        pm = re.search(r"^Path = (.+)$", block, re.M)
        if pm and pm.group(1).strip().upper() == "R-LIST":
            mm = re.search(r"^Modified = (.+)$", block, re.M)
            if mm:
                rlist_modified = mm.group(1).strip()
                break
    return rlist_modified, created


def canonical_ts(raw: str) -> str:
    """'1999-05-26 04:09:36.0000000' -> '1999-05-26 04:09:36'."""
    m = re.match(r"(\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2})", raw)
    if not m:
        raise ValueError(f"не удалось разобрать дату архива: {raw!r}")
    return m.group(1)


def write_decoded(dest_dir: Path, out_dir: Path, stats: dict) -> None:
    """Сохранить CP866-файлы среза как UTF-8 в decoded/<lowername>/.

    Переводы строк не трогаем (newline=''), поэтому CRLF сохраняется.
    Считаем статистику: сколько файлов, есть ли U+FFFD, сходится ли
    обратное кодирование в CP866 с исходными байтами.
    """
    out_dir.mkdir(parents=True, exist_ok=True)
    for name in DECODED_NAMES:
        src = find_file(dest_dir, name)
        if src is None:
            continue
        raw = src.read_bytes()
        text = raw.decode("cp866", errors="replace")
        target = out_dir / name.upper()
        with target.open("w", encoding="utf-8", newline="") as fh:
            fh.write(text)
        stats["files"] += 1
        stats["by_name"][name.upper()] = stats["by_name"].get(name.upper(), 0) + 1
        if "\ufffd" in text:
            stats["replacement_chars"] += text.count("\ufffd")
            stats["files_with_replacement"].append(str(target))
        elif text.encode("cp866", errors="replace") != raw:
            stats["roundtrip_failed"].append(str(target))


def check_decoded_tree(root: Path) -> dict:
    """Проверить, что decoded/ — валидный UTF-8 и содержит кириллицу/рамки."""
    result = {
        "files": 0,
        "invalid_utf8": [],
        "cyrillic_name_found": False,
        "history_header_found": False,
        "box_drawing_found": False,
    }
    for path in sorted(root.rglob("*")):
        if not path.is_file():
            continue
        result["files"] += 1
        try:
            text = path.read_text(encoding="utf-8")
        except UnicodeDecodeError:
            result["invalid_utf8"].append(str(path))
            continue
        if "Сергей Орловский" in text:
            result["cyrillic_name_found"] = True
        if "Партия номер" in text:
            result["history_header_found"] = True
        if "║" in text:
            result["box_drawing_found"] = True
    return result


def ensure_extracted(archive: Path, dest: Path, report_warnings: list[str]) -> None:
    """Распаковать архив в dest, если там ещё нет нужных файлов."""
    if find_file(dest, "R-LIST") and find_file(dest, "HISTORY"):
        return
    dest.mkdir(parents=True, exist_ok=True)
    report_warnings.append(f"Распаковка {archive.name} в {dest}")
    if archive.suffix.lower() == ".arj":
        subprocess.run(
            ["arj", "x", "-y", "-i", str(archive)],
            cwd=str(dest), check=True, capture_output=True,
        )
    else:
        subprocess.run(
            ["7z", "x", "-y", str(archive), f"-o{dest}"],
            check=True, capture_output=True,
        )


# --------------------------------------------------------------------------
# Парсеры табличных списков (R-LIST / N-LIST / FAMEHALL)
# --------------------------------------------------------------------------

def parse_list_file(path: Path, kind: str, version: int,
                    anomalies: list[str], warnings: list[str]) -> list[dict]:
    """Разобрать R-LIST/N-LIST/FAMEHALL. kind: rlist|nlist|famehall."""
    rows: list[dict] = []
    ranks: list[int] = []
    for lineno, raw in enumerate(read_cp866(path), 1):
        if not raw.startswith("║") or not ROW_RE.match(raw):
            continue
        had_ctrl = has_ctrl(raw)
        line = clean_ctrl(raw)
        body = line.strip()
        if body.endswith("║"):
            body = body[:-1]
        if body.startswith("║"):
            body = body[1:]
        cells = [c.strip() for c in re.split(r"[║│]", body)]
        rank = int(ROW_RE.match(line).group(1))
        if len(cells) < 5:
            anomalies.append(
                f"{path.parent.name}/{path.name}: строка {lineno}: "
                f"ожидалось >=5 колонок, получено {len(cells)}: {raw!r}"
            )
            continue
        if len(cells) > 6:
            warnings.append(
                f"{path.parent.name}/{path.name}: строка {lineno}: "
                f"лишние колонки ({len(cells)}), берём первые 5-6"
            )
        name = cells[1]
        address = cells[2]
        games, games_tail = parse_int_prefix(cells[3])
        rating, rating_tail = parse_int_prefix(cells[4])
        if games is None or rating is None:
            anomalies.append(
                f"{path.parent.name}/{path.name}: строка {lineno}: "
                f"не разобраны games/rating: {raw!r}"
            )
            continue
        if games_tail:
            warnings.append(
                f"{path.parent.name}/{path.name}: строка {lineno}: "
                f"хвост после числа партий {games_tail!r} проигнорирован"
            )
        if rating_tail:
            warnings.append(
                f"{path.parent.name}/{path.name}: строка {lineno}: "
                f"хвост после рейтинга {rating_tail!r} проигнорирован "
                f"(строка {raw!r})"
            )
        row = {
            "rank": rank,
            "name": name,
            "name_norm": norm_name(name),
            "address": address,
            "games": games,
            "rating": rating,
            "flag": "ctrl-normalized" if had_ctrl else "",
        }
        if kind == "famehall":
            last_game = last_year = last_month = None
            if len(cells) >= 6 and cells[5]:
                lm = LAST_GAME_RE.match(cells[5])
                if lm:
                    last_game = cells[5]
                    last_year = int(lm.group(1))
                    last_month = int(lm.group(2))
                else:
                    warnings.append(
                        f"{path.parent.name}/{path.name}: строка {lineno}: "
                        f"не разобрана 'Последняя партия' {cells[5]!r}"
                    )
            row.update(last_game=last_game, last_game_year=last_year,
                       last_game_month=last_month)
        rows.append(row)
        ranks.append(rank)

    expected = list(range(1, len(rows) + 1))
    if ranks != expected:
        missing = sorted(set(range(1, max(ranks) + 1)) - set(ranks)) if ranks else []
        anomalies.append(
            f"{path.parent.name}/{path.name}: ранги не 1..N "
            f"(строк {len(rows)}, дубликаты/пропуски; пропущены: {missing[:20]})"
        )
    return rows


# --------------------------------------------------------------------------
# Парсер HISTORY
# --------------------------------------------------------------------------

def parse_history(path: Path, version: int,
                  anomalies: list[str], warnings: list[str]) -> list[dict]:
    games: list[dict] = []
    cur: dict | None = None

    def finalize(game: dict) -> None:
        if not game["players"]:
            anomalies.append(
                f"{path.parent.name}/HISTORY: партия {game['game_no']} без игроков"
            )
        games.append(game)

    for lineno, raw in enumerate(read_cp866(path), 1):
        had_ctrl = has_ctrl(raw)
        line = clean_ctrl(raw)
        if had_ctrl:
            warnings.append(
                f"{path.parent.name}/HISTORY: строка {lineno}: "
                f"управляющие символы заменены пробелами"
            )
        m = GAME_NO_RE.match(line)
        if m:
            if cur is not None:
                finalize(cur)
            cur = {
                "game_no": int(m.group(1)),
                "game_master": None,
                "game_id": None,
                "finished_date": None,
                "finished_date_iso": None,
                "avg_rating": None,
                "players": [],
            }
            continue
        if cur is None:
            continue
        m = re.match(r"^ГеймМастер\s*:\s*(.*)$", line)
        if m:
            cur["game_master"] = m.group(1).strip()
            continue
        m = re.match(r"^ID\s*:\s*(.*)$", line)
        if m:
            cur["game_id"] = m.group(1).strip()
            continue
        m = re.match(r"^Закончилась\s*:\s*(.*)$", line)
        if m:
            value = m.group(1).strip()
            cur["finished_date"] = value
            fm = FINISHED_RE.match(value)
            if fm:
                day, month, year = (int(x) for x in fm.groups())
                cur["finished_date_iso"] = f"{year:04d}-{month:02d}-{day:02d}"
            else:
                warnings.append(
                    f"{path.parent.name}/HISTORY: партия {cur['game_no']}: "
                    f"нестандартная дата окончания {value!r}"
                )
            continue
        m = re.match(r"^Средний рейтинг\s*:\s*(.*)$", line)
        if m:
            value = m.group(1).strip()
            try:
                cur["avg_rating"] = float(value.replace(",", "."))
            except ValueError:
                warnings.append(
                    f"{path.parent.name}/HISTORY: партия {cur['game_no']}: "
                    f"не разобран средний рейтинг {value!r}"
                )
            continue
        if line.startswith("│") and "Игрок" not in line:
            cells = line.split("│")
            if len(cells) < 6:
                anomalies.append(
                    f"{path.parent.name}/HISTORY: строка {lineno}: "
                    f"мало колонок в строке игрока: {raw!r}"
                )
                continue
            name = cells[1].strip()
            try:
                old = int(cells[2].strip())
                game = int(cells[3].strip())
                new = int(cells[4].strip())
            except ValueError:
                anomalies.append(
                    f"{path.parent.name}/HISTORY: строка {lineno}: "
                    f"не разобраны рейтинги игрока: {raw!r}"
                )
                continue
            cur["players"].append({
                "player_order": len(cur["players"]) + 1,
                "player_name": name,
                "name_norm": norm_name(name),
                "old_rating": old,
                "game_rating": game,
                "new_rating": new,
            })
    if cur is not None:
        finalize(cur)

    numbers = [g["game_no"] for g in games]
    if numbers != list(range(1, len(games) + 1)):
        anomalies.append(
            f"{path.parent.name}/HISTORY: номера партий не 1..N "
            f"(получено {len(games)}, первые {numbers[:5]}, последние {numbers[-5:]})"
        )
    if numbers and max(numbers) != version:
        anomalies.append(
            f"{path.parent.name}/HISTORY: максимальная партия {max(numbers)} "
            f"не совпадает с версией среза {version}"
        )
    return games


# --------------------------------------------------------------------------
# Источники срезов
# --------------------------------------------------------------------------

def discover_archives(source: Path) -> tuple[dict[int, Path], list[Path]]:
    versions: dict[int, Path] = {}
    duplicates: list[Path] = []
    for entry in sorted(source.iterdir()):
        if not entry.is_file():
            continue
        m = ARCHIVE_RE.match(entry.name)
        if m:
            versions.setdefault(int(m.group(1)), entry)
        elif DUPLICATE_RE.match(entry.name):
            duplicates.append(entry)
    return versions, duplicates


# --------------------------------------------------------------------------
# Основная сборка
# --------------------------------------------------------------------------

def build(source: Path, extracted: Path, out: Path, decoded: Path) -> dict:
    anomalies: list[str] = []
    warnings: list[str] = []
    versions, duplicates = discover_archives(source)

    if decoded.exists():
        shutil.rmtree(decoded)
    decoded.mkdir(parents=True, exist_ok=True)
    decoded_stats = {
        "files": 0,
        "by_name": {},
        "replacement_chars": 0,
        "files_with_replacement": [],
        "roundtrip_failed": [],
    }

    excluded = []
    for dup in duplicates:
        info = {
            "archive": dup.name,
            "sha256": sha256(dup),
            "reason": "дубликат среза (побайтово совпадает с rlist257)",
        }
        twin = versions.get(257)
        if twin is not None:
            twin_hash = sha256(twin)
            info["compared_with"] = twin.name
            info["compared_sha256"] = twin_hash
            info["identical"] = twin_hash == info["sha256"]
            if twin_hash != info["sha256"]:
                warnings.append(
                    f"{dup.name} не совпадает побайтово с {twin.name}, "
                    f"но исключён как дубликат без номера версии"
                )
        excluded.append(info)
        anomalies.append(
            f"Исключён дубликат {dup.name} (sha256 {info['sha256'][:12]}...), "
            f"совпадает с {twin.name if twin else 'rlist257'}"
        )

    if not versions:
        raise SystemExit(f"В {source} не найдено архивов RLIST<номер>.ARJ/RAR")

    # ---------------- 1. Разбор всех срезов ----------------
    parsed: list[dict] = []
    for version in sorted(versions):
        archive = versions[version]
        dest = extracted / f"rlist{version}"
        ensure_extracted(archive, dest, warnings)
        write_decoded(dest, decoded / dest.name, decoded_stats)

        raw_ts, created = archive_rlist_timestamp(archive)
        if raw_ts is None:
            raise SystemExit(f"В архиве {archive.name} нет файла R-LIST")
        archive_ts = canonical_ts(raw_ts)
        snapshot_date = archive_ts[:10]
        snapshot_ts = archive_ts[:10] + "T" + archive_ts[11:19]
        date_note = None
        fix = DATE_FIXES.get(version)
        if fix:
            snapshot_date = fix["snapshot_date"]
            snapshot_ts = fix["snapshot_ts"]
            date_note = fix["date_note"]
            anomalies.append(
                f"Версия {version}: дата среза исправлена с {archive_ts} "
                f"на {snapshot_ts} (опечатка года в архиве)"
            )

        rlist_path = find_file(dest, "R-LIST")
        history_path = find_file(dest, "HISTORY")
        famehall_path = find_file(dest, "FAMEHALL")
        nlist_path = find_file(dest, "N-LIST")

        rlist = parse_list_file(rlist_path, "rlist", version, anomalies, warnings) if rlist_path else []
        famehall = parse_list_file(famehall_path, "famehall", version, anomalies, warnings) if famehall_path else []
        nlist = parse_list_file(nlist_path, "nlist", version, anomalies, warnings) if nlist_path else []
        history = parse_history(history_path, version, anomalies, warnings) if history_path else []
        if not rlist_path:
            anomalies.append(f"Версия {version}: нет файла R-LIST")

        parsed.append({
            "version": version,
            "archive": archive.name,
            "archive_ts": archive_ts,
            "created": created,
            "snapshot_date": snapshot_date,
            "snapshot_ts": snapshot_ts,
            "date_note": date_note,
            "rlist": rlist,
            "famehall": famehall,
            "nlist": nlist,
            "history": history,
        })

    # ---------------- 2. Персоны ----------------
    # Конфликт: в одном срезе в одной таблице более одной записи с тем же
    # name_norm. Такие имена делим на персоны по адресу.
    conflict_addresses: dict[str, set[str]] = defaultdict(set)
    all_addresses: dict[str, set[str]] = defaultdict(set)
    conflict_where: dict[str, list[str]] = defaultdict(list)
    display_names: dict[str, Counter] = defaultdict(Counter)
    for snap in parsed:
        for kind in ("rlist", "nlist", "famehall"):
            per_name: dict[str, list[dict]] = defaultdict(list)
            for row in snap[kind]:
                per_name[row["name_norm"]].append(row)
                display_names[row["name_norm"]][row["name"]] += 1
                all_addresses[row["name_norm"]].add(row["address"])
            for name_norm, rows in per_name.items():
                if len(rows) > 1:
                    addresses = {r["address"] for r in rows}
                    conflict_addresses[name_norm].update(addresses)
                    conflict_where[name_norm].append(
                        f"rlist{snap['version']}/{kind}: "
                        + ", ".join(sorted(addresses))
                    )

    def best_display(name_norm: str) -> str:
        counter = display_names[name_norm]
        return sorted(counter.items(), key=lambda kv: (-kv[1], kv[0]))[0][0]

    person_keys: list[tuple[str, str, str | None]] = []  # (key, name_norm, distinguisher)
    for name_norm in sorted(display_names):
        if name_norm in conflict_addresses:
            for address in sorted(all_addresses[name_norm]):
                person_keys.append((f"{name_norm}|{address}", name_norm, address))
        else:
            person_keys.append((name_norm, name_norm, None))

    person_id_by_key = {key: idx for idx, (key, _, _) in enumerate(person_keys, 1)}

    def person_key_for(name_norm: str, address: str) -> str:
        if name_norm in conflict_addresses:
            return f"{name_norm}|{address}"
        return name_norm

    # ---------------- 3. Запись в SQLite ----------------
    for suffix in ("", "-wal", "-shm"):
        candidate = Path(str(out) + suffix)
        if candidate.exists():
            candidate.unlink()
    out.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(out))
    conn.execute("PRAGMA foreign_keys = ON")
    conn.executescript(SCHEMA)

    for idx, (key, name_norm, distinguisher) in enumerate(person_keys, 1):
        conn.execute(
            "INSERT INTO persons(id, person_key, name_norm, display_name, distinguisher) "
            "VALUES (?,?,?,?,?)",
            (idx, key, name_norm, best_display(name_norm), distinguisher),
        )

    for snap_id, snap in enumerate(parsed, 1):
        conn.execute(
            "INSERT INTO snapshots(id, version, snapshot_date, snapshot_ts, archive_ts, "
            "source_archive, date_note, rlist_count, famehall_count, nlist_count, "
            "history_games_count) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
            (
                snap_id, snap["version"], snap["snapshot_date"], snap["snapshot_ts"],
                snap["archive_ts"], snap["archive"], snap["date_note"],
                len(snap["rlist"]), len(snap["famehall"]), len(snap["nlist"]),
                len(snap["history"]),
            ),
        )
        for row in snap["rlist"]:
            conn.execute(
                "INSERT INTO rlist_entries(snapshot_id, rank, name, name_norm, "
                "person_id, address, games, rating, flag) VALUES (?,?,?,?,?,?,?,?,?)",
                (
                    snap_id, row["rank"], row["name"], row["name_norm"],
                    person_id_by_key[person_key_for(row["name_norm"], row["address"])],
                    row["address"], row["games"], row["rating"], row["flag"],
                ),
            )
        for row in snap["nlist"]:
            conn.execute(
                "INSERT INTO nlist_entries(snapshot_id, rank, name, name_norm, "
                "person_id, address, games, rating, flag) VALUES (?,?,?,?,?,?,?,?,?)",
                (
                    snap_id, row["rank"], row["name"], row["name_norm"],
                    person_id_by_key[person_key_for(row["name_norm"], row["address"])],
                    row["address"], row["games"], row["rating"], row["flag"],
                ),
            )
        for row in snap["famehall"]:
            conn.execute(
                "INSERT INTO famehall_entries(snapshot_id, rank, name, name_norm, "
                "person_id, address, games, rating, last_game, last_game_year, "
                "last_game_month) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                (
                    snap_id, row["rank"], row["name"], row["name_norm"],
                    person_id_by_key[person_key_for(row["name_norm"], row["address"])],
                    row["address"], row["games"], row["rating"],
                    row["last_game"], row["last_game_year"], row["last_game_month"],
                ),
            )
        for game in snap["history"]:
            conn.execute(
                "INSERT INTO history_games(snapshot_id, game_no, game_master, game_id, "
                "finished_date, finished_date_iso, avg_rating) VALUES (?,?,?,?,?,?,?)",
                (
                    snap_id, game["game_no"], game["game_master"], game["game_id"],
                    game["finished_date"], game["finished_date_iso"], game["avg_rating"],
                ),
            )
            for player in game["players"]:
                name_norm = player["name_norm"]
                pid = None
                if name_norm not in conflict_addresses:
                    pid = person_id_by_key.get(name_norm)
                conn.execute(
                    "INSERT INTO history_entries(snapshot_id, game_no, player_order, "
                    "player_name, name_norm, person_id, old_rating, game_rating, "
                    "new_rating) VALUES (?,?,?,?,?,?,?,?,?)",
                    (
                        snap_id, game["game_no"], player["player_order"],
                        player["player_name"], name_norm, pid,
                        player["old_rating"], player["game_rating"],
                        player["new_rating"],
                    ),
                )
    conn.commit()

    # ---------------- 4. Проверки ----------------
    dates = [(s["version"], s["snapshot_date"]) for s in parsed]
    date_sorted = all(dates[i][1] <= dates[i + 1][1] for i in range(len(dates) - 1))
    if not date_sorted:
        anomalies.append("Даты срезов не монотонны по возрастанию версии")

    integrity = conn.execute("PRAGMA integrity_check").fetchone()[0]
    fk_rows = conn.execute("PRAGMA foreign_key_check").fetchall()

    # Проверка, что текст в БД действительно UTF-8 (кириллица не побилась).
    cyr_sample = "Сергей Орловский"
    text_columns = (
        ("rlist_entries", "name"),
        ("nlist_entries", "name"),
        ("famehall_entries", "name"),
        ("history_entries", "player_name"),
        ("persons", "display_name"),
    )
    cyr_sample_hits = {}
    replacement_hits = {}
    for table, column in text_columns:
        cyr_sample_hits[f"{table}.{column}"] = conn.execute(
            f"SELECT COUNT(*) FROM {table} WHERE {column} = ?", (cyr_sample,)
        ).fetchone()[0]
        replacement_hits[f"{table}.{column}"] = conn.execute(
            f"SELECT COUNT(*) FROM {table} WHERE instr({column}, char(65533)) > 0"
        ).fetchone()[0]
    game_masters = [
        r[0] for r in conn.execute(
            "SELECT DISTINCT game_master FROM history_games WHERE game_master IS NOT NULL")
    ]
    cyr_gm = sorted(g for g in game_masters if re.search(r"[А-Яа-яЁё]", g))
    decoded_checks = check_decoded_tree(decoded)

    def scalar(sql: str):
        return conn.execute(sql).fetchone()[0]

    totals = {
        "snapshots": scalar("SELECT COUNT(*) FROM snapshots"),
        "persons": scalar("SELECT COUNT(*) FROM persons"),
        "rlist_entries": scalar("SELECT COUNT(*) FROM rlist_entries"),
        "famehall_entries": scalar("SELECT COUNT(*) FROM famehall_entries"),
        "nlist_entries": scalar("SELECT COUNT(*) FROM nlist_entries"),
        "history_games": scalar("SELECT COUNT(*) FROM history_games"),
        "history_entries": scalar("SELECT COUNT(*) FROM history_entries"),
        "history_entries_with_person": scalar(
            "SELECT COUNT(*) FROM history_entries WHERE person_id IS NOT NULL"),
        "history_entries_without_person": scalar(
            "SELECT COUNT(*) FROM history_entries WHERE person_id IS NULL"),
        "rlist_ctrl_rows": scalar(
            "SELECT COUNT(*) FROM rlist_entries WHERE flag <> ''"),
        "nlist_ctrl_rows": scalar(
            "SELECT COUNT(*) FROM nlist_entries WHERE flag <> ''"),
    }

    per_snapshot = []
    for row in conn.execute(
        "SELECT version, snapshot_date, source_archive, rlist_count, famehall_count, "
        "nlist_count, history_games_count FROM snapshots ORDER BY version"
    ):
        per_snapshot.append({
            "version": row[0], "snapshot_date": row[1], "source_archive": row[2],
            "rlist": row[3], "famehall": row[4], "nlist": row[5],
            "history_games": row[6],
        })

    # Конфликтные имена -> персоны
    conflicts = {}
    for name_norm in sorted(conflict_addresses):
        persons = [
            {"person_id": person_id_by_key[key], "person_key": key,
             "display_name": best_display(name_norm), "distinguisher": dist}
            for key, nn, dist in person_keys if nn == name_norm
        ]
        conflicts[name_norm] = {
            "addresses": sorted(conflict_addresses[name_norm]),
            "all_addresses": sorted(all_addresses[name_norm]),
            "persons": persons,
            "occurrences": conflict_where[name_norm][:10],
        }
        anomalies.append(
            f"Конфликтное имя {name_norm!r}: {len(persons)} персоны по адресам "
            f"{sorted(all_addresses[name_norm])}"
        )

    # Повреждённая строка rlist246/FAMEHALL
    damaged = [w for w in warnings if "rlist246/FAMEHALL" in w and "хвост после рейтинга" in w]
    for line in damaged:
        anomalies.append("Повреждённая строка (управляющие символы): " + line)

    report = {
        "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "paths": {
            "source": str(source),
            "extracted": str(extracted),
            "decoded": str(decoded),
            "database": str(out),
        },
        "snapshots": len(parsed),
        "version_range": [parsed[0]["version"], parsed[-1]["version"]],
        "date_range": {
            "min": min(d for _, d in dates),
            "max": max(d for _, d in dates),
            "min_version": min(dates, key=lambda x: x[1])[0],
            "max_version": max(dates, key=lambda x: x[1])[0],
        },
        "totals": totals,
        "decoded": {
            "path": str(decoded),
            "files": decoded_stats["files"],
            "by_name": decoded_stats["by_name"],
            "replacement_chars": decoded_stats["replacement_chars"],
            "files_with_replacement": decoded_stats["files_with_replacement"],
            "roundtrip_failed": decoded_stats["roundtrip_failed"],
            "checks": decoded_checks,
        },
        "encoding_checks": {
            "db_cyrillic_sample": {
                "value": cyr_sample,
                "hits": cyr_sample_hits,
                "total": sum(cyr_sample_hits.values()),
            },
            "db_replacement_char_rows": replacement_hits,
            "db_game_masters_with_cyrillic": cyr_gm,
        },
        "checks": {
            "sqlite_integrity_check": integrity,
            "foreign_key_check_empty": len(fk_rows) == 0,
            "foreign_key_check_rows": [list(r) for r in fk_rows],
            "snapshot_dates_monotonic": date_sorted,
            "unique_snapshots": totals["snapshots"] == len(parsed),
            "decoded_files_match": decoded_stats["files"] == decoded_checks["files"],
            "decoded_utf8_valid": not decoded_checks["invalid_utf8"],
            "rlist_ranks_checked": True,
            "famehall_ranks_checked": True,
            "nlist_ranks_checked": True,
            "history_games_checked": True,
        },
        "excluded_duplicates": excluded,
        "conflicts": conflicts,
        "per_snapshot": per_snapshot,
        "anomalies": anomalies,
        "warnings": warnings,
    }
    conn.close()
    return report


# --------------------------------------------------------------------------
# CLI
# --------------------------------------------------------------------------

def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Собрать SQLite-базу из архивов VGAP R-LIST")
    parser.add_argument("--source", default="/home/max/Coding/VPA/VGAP_Rlist",
                        help="каталог с архивами RLIST*.ARJ/RAR")
    parser.add_argument("--extracted", default=str(WS / "extracted"),
                        help="каталог с распакованными срезами rlist<NNN>/")
    parser.add_argument("--out", default=str(WS / "rlist.db"),
                        help="путь к создаваемой SQLite базе")
    parser.add_argument("--decoded", default=str(WS / "decoded"),
                        help="каталог для UTF-8-копий файлов срезов")
    parser.add_argument("--report", default=str(WS / "build_report.json"),
                        help="путь к JSON-отчёту")
    args = parser.parse_args(argv)

    source = Path(args.source).expanduser().resolve()
    extracted = Path(args.extracted).expanduser().resolve()
    out = Path(args.out).expanduser().resolve()
    decoded = Path(args.decoded).expanduser().resolve()
    report_path = Path(args.report).expanduser().resolve()

    if not source.is_dir():
        raise SystemExit(f"Нет каталога-источника: {source}")

    report = build(source, extracted, out, decoded)
    report_path.parent.mkdir(parents=True, exist_ok=True)
    report_path.write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    totals = report["totals"]
    print(f"БД:      {out}")
    print(f"Отчёт:   {report_path}")
    print(f"Срезов:  {report['snapshots']} "
          f"(версии {report['version_range'][0]}..{report['version_range'][1]}, "
          f"даты {report['date_range']['min']}..{report['date_range']['max']})")
    print("Записей: " + ", ".join(f"{k}={v}" for k, v in totals.items()))
    print(f"Аномалий: {len(report['anomalies'])}, предупреждений: {len(report['warnings'])}")
    print(f"decoded: {report['decoded']['files']} файлов в {decoded}")
    print(f"integrity_check: {report['checks']['sqlite_integrity_check']}, "
          f"foreign_key_check пуст: {report['checks']['foreign_key_check_empty']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
