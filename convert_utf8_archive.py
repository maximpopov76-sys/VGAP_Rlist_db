#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Перекодировать весь extracted/ из CP866 в UTF-8 и упаковать в tar.gz.

Вход:  extracted/ (сырые CP866-оригиналы, НЕ изменяются)
Выход: utf8/                     — та же структура путей, файлы в UTF-8
       vgap_rlist_utf8.tar.gz     — один архив с верхним каталогом vgap_rlist_utf8/
       convert_report.json       — отчёт о проверках

Только стандартная библиотека Python 3.10+.
"""

from __future__ import annotations

import argparse
import gzip
import hashlib
import io
import json
import re
import shutil
import sys
import tarfile
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

WS = Path(__file__).resolve().parent
ARCHIVE_TOP = "vgap_rlist_utf8"


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def list_files(root: Path) -> list[Path]:
    return sorted(
        (p.relative_to(root) for p in root.rglob("*") if p.is_file()),
        key=lambda p: p.as_posix(),
    )


def write_utf8_tree(extracted: Path, utf8: Path) -> dict:
    """Декодировать все файлы CP866 -> UTF-8. Вернуть статистику."""
    if utf8.exists():
        shutil.rmtree(utf8)
    utf8.mkdir(parents=True, exist_ok=True)

    rels = list_files(extracted)
    by_name: Counter[str] = Counter()
    replacement_chars = 0
    files_with_replacement: list[str] = []
    roundtrip_failed: list[str] = []
    for rel in rels:
        raw = (extracted / rel).read_bytes()
        text = raw.decode("cp866", errors="replace")
        target = utf8 / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        with target.open("w", encoding="utf-8", newline="") as fh:
            fh.write(text)
        by_name[rel.name.upper()] += 1
        if "\ufffd" in text:
            replacement_chars += text.count("\ufffd")
            files_with_replacement.append(rel.as_posix())
        elif text.encode("cp866", errors="replace") != raw:
            roundtrip_failed.append(rel.as_posix())
    return {
        "files": len(rels),
        "by_name": dict(sorted(by_name.items())),
        "replacement_chars": replacement_chars,
        "files_with_replacement": files_with_replacement,
        "roundtrip_failed": roundtrip_failed,
    }


def build_archive(utf8: Path, archive: Path) -> None:
    """Детерминированный tar.gz: mtime=0, uid/gid=0, порядок путей сортирован."""
    rels = list_files(utf8)
    archive.parent.mkdir(parents=True, exist_ok=True)
    with archive.open("wb") as fh:
        with gzip.GzipFile(filename="", mode="wb", fileobj=fh, mtime=0,
                           compresslevel=9) as gz:
            with tarfile.open(fileobj=gz, mode="w",
                              format=tarfile.USTAR_FORMAT) as tar:
                for rel in rels:
                    data = (utf8 / rel).read_bytes()
                    info = tarfile.TarInfo(f"{ARCHIVE_TOP}/{rel.as_posix()}")
                    info.size = len(data)
                    info.mtime = 0
                    info.mode = 0o644
                    info.uid = info.gid = 0
                    info.uname = info.gname = ""
                    tar.addfile(info, io.BytesIO(data))


def check_archive(archive: Path) -> dict:
    """Прочитать архив обратно: количество, имена, строгий UTF-8."""
    names: list[str] = []
    bad_utf8: list[str] = []
    with tarfile.open(archive, mode="r:gz") as tar:
        for member in tar:
            if not member.isfile():
                continue
            names.append(member.name)
            data = tar.extractfile(member).read()
            try:
                data.decode("utf-8", errors="strict")
            except UnicodeDecodeError:
                bad_utf8.append(member.name)
    return {"members": len(names), "bad_utf8": bad_utf8, "names": names}


def check_utf8_tree(utf8: Path) -> dict:
    bad: list[str] = []
    for rel in list_files(utf8):
        try:
            (utf8 / rel).read_text(encoding="utf-8", errors="strict")
        except UnicodeDecodeError:
            bad.append(rel.as_posix())
    return {"files": len(list_files(utf8)), "bad_utf8": bad}


def find_samples(utf8: Path) -> dict:
    """Выборочная проверка кириллицы и рамок."""
    samples = {
        "cyrillic_name": {"needle": "Сергей Орловский", "file": None},
        "history_header": {"needle": "Партия номер", "file": None},
        "box_drawing": {"needle": "║", "file": None},
        "famehall_header": {"needle": "Игрок", "file": None},
    }
    rels = list_files(utf8)
    # сначала numbered-срезы, дубликат rlist/ — в конце
    rels = [r for r in rels if r.parts[0] != "rlist"] + [r for r in rels if r.parts[0] == "rlist"]
    for rel in rels:
        text = (utf8 / rel).read_text(encoding="utf-8")
        for name, sample in samples.items():
            if sample["file"] is None and sample["needle"] in text:
                sample["file"] = rel.as_posix()
        if all(s["file"] for s in samples.values()):
            break
    return samples


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Перекодировать extracted/ (CP866) в UTF-8 и упаковать в tar.gz")
    parser.add_argument("--extracted", default=str(WS / "extracted"),
                        help="каталог с сырыми CP866-файлами (не изменяется)")
    parser.add_argument("--utf8", default=str(WS / "utf8"),
                        help="каталог для UTF-8-копий")
    parser.add_argument("--archive", default=str(WS / "vgap_rlist_utf8.tar.gz"),
                        help="итоговый tar.gz")
    parser.add_argument("--report", default=str(WS / "convert_report.json"),
                        help="JSON-отчёт")
    args = parser.parse_args(argv)

    extracted = Path(args.extracted).expanduser().resolve()
    utf8 = Path(args.utf8).expanduser().resolve()
    archive = Path(args.archive).expanduser().resolve()
    report_path = Path(args.report).expanduser().resolve()

    if not extracted.is_dir():
        raise SystemExit(f"Нет каталога: {extracted}")

    conversion = write_utf8_tree(extracted, utf8)
    build_archive(utf8, archive)
    tree_check = check_utf8_tree(utf8)
    archive_check = check_archive(archive)
    samples = find_samples(utf8)

    source_files = len(list_files(extracted))
    counts_match = (
        source_files == conversion["files"]
        == tree_check["files"] == archive_check["members"]
    )

    report = {
        "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "paths": {
            "extracted": str(extracted),
            "utf8": str(utf8),
            "archive": str(archive),
        },
        "source_files": source_files,
        "utf8_files": tree_check["files"],
        "archive_members": archive_check["members"],
        "counts_match": counts_match,
        "by_name": conversion["by_name"],
        "replacement_chars": conversion["replacement_chars"],
        "files_with_replacement": conversion["files_with_replacement"],
        "roundtrip_failed": conversion["roundtrip_failed"],
        "utf8_strict_ok": not tree_check["bad_utf8"],
        "utf8_bad": tree_check["bad_utf8"],
        "archive_utf8_strict_ok": not archive_check["bad_utf8"],
        "archive_bad_utf8": archive_check["bad_utf8"],
        "archive": {
            "path": str(archive),
            "size_bytes": archive.stat().st_size,
            "sha256": sha256_file(archive),
        },
        "samples": samples,
    }
    report_path.parent.mkdir(parents=True, exist_ok=True)
    report_path.write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    print(f"UTF-8:   {utf8} ({report['utf8_files']} файлов)")
    print(f"Архив:   {archive} "
          f"({report['archive']['size_bytes']} байт, "
          f"sha256 {report['archive']['sha256']})")
    print(f"Отчёт:   {report_path}")
    print(f"Файлов:  extracted={source_files}, utf8={tree_check['files']}, "
          f"archive={archive_check['members']} -> совпадает: {counts_match}")
    print(f"UTF-8 strict: utf8={report['utf8_strict_ok']}, "
          f"archive={report['archive_utf8_strict_ok']}, "
          f"replacement={conversion['replacement_chars']}, "
          f"roundtrip_failed={len(conversion['roundtrip_failed'])}")
    for name, sample in samples.items():
        print(f"  {name}: {sample['needle']!r} -> {sample['file']}")
    return 0 if counts_match and report["utf8_strict_ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
