"""Rebuild the starter database from the original files with MDB Tools."""

import argparse
import csv
import io
import os
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import ZipFile

from .storage import DEFAULT_DB, connect, import_book, initialize


ROOT = DEFAULT_DB.parent


def export_rows(exporter, database, table):
    result = subprocess.run(
        [exporter, "-D", "%Y-%m-%d", "-T", "%Y-%m-%d %H:%M:%S", str(database), table],
        capture_output=True, check=True, encoding="utf-8",
        env={**os.environ, "MDB_JET3_CHARSET": "CP1251", "MDBICONV": "UTF-8"},
    )
    return list(csv.DictReader(io.StringIO(result.stdout, newline="")))


def load_legacy(db, data, building_rooms):
    db.executemany(
        "INSERT OR IGNORE INTO weekdays VALUES (?, ?)",
        ((r["Код_ДняНедели"], r["ДеньНедели"]) for r in data["ДнмНедели"]),
    )
    db.executemany(
        "INSERT OR IGNORE INTO slots VALUES (?, ?, ?, ?)",
        (
            (r["Код_ВремениЗанятий"], r["№Занятия"], r["НачалоВЗ"][11:16], r["КонецВЗ"][11:16])
            for r in data["ВремяЗанятий"]
        ),
    )
    db.executemany(
        "INSERT OR IGNORE INTO legacy_groups VALUES (?, ?, ?, ?)",
        ((r["Код_Группы"], r["ШифрГр"], r["ГодГр"], r["№Гр"]) for r in data["Группы"]),
    )
    room_sql = """
        INSERT OR IGNORE INTO rooms
        (source, source_key, number, building, name, category, floor, seats, equipment, is_teaching)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
    """
    db.executemany(
        room_sql,
        (
            ("Расписание_3.mdb", r["Код_Помещения"], r["№ппП"], None, r["НаименованиеП"],
             r["ТипП"], r["ЭтажП"] or None, r["МестП"] or None, None,
             r["ТипП"] == "Учебное помещение")
            for r in data["Помещения"]
        ),
    )
    db.executemany(
        room_sql,
        (
            ("здание.accdb", r["ID"] or r["kod"], r["kod"], "uk1_liter_a1a2",
             r["dop_name"] or r["name"], r["name"], None, None,
             "\n\n".join(filter(None, (
                 r["equipment_training"], r["equipment_training_ovz"],
                 r["equipment_practice"], r["equipment_practice_ovz"],
             ))), 1)
            for r in building_rooms
        ),
    )
    room_ids = dict(db.execute(
        "SELECT source_key, id FROM rooms WHERE source = 'Расписание_3.mdb'"
    ).fetchall())
    subjects = {r["Код_Дисциплины"]: r["Дисциплина"] for r in data["Дисциплины"]}
    teachers = {
        r["Код_Сотрудника"]: " ".join(
            r[key].strip() for key in ("ФамилияС", "ИмяС", "ОтчествоС") if r[key].strip()
        )
        for r in data["Сотрудники"]
    }
    db.executemany(
        "INSERT OR IGNORE INTO legacy_schedule VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            (r["Код_Расписания"], r["СеместрР"] or None, r["КодДняНеделиР"] or None,
             r["КодПарыР"] or None, r["КодГруппыР"] or None,
             subjects.get(r["КодДисциплиныР"]), teachers.get(r["КодПреподавателяР"]),
             r["ТипЗанятийР"] or None, room_ids.get(r["КодПомещенияР"]), r["ДатаР"][:10] or None)
            for r in data["Расписание"]
        ),
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", type=Path, default=DEFAULT_DB)
    parser.add_argument("--archive", type=Path, default=ROOT / "Расписание_3.zip")
    parser.add_argument("--rooms", type=Path, default=ROOT / "здание.accdb")
    parser.add_argument("--book", type=Path, default=ROOT / "Книга_Раписание.xlsx")
    parser.add_argument("--mdb-export", default="mdb-export")
    args = parser.parse_args()
    tables = ("Группы", "ВремяЗанятий", "ДнмНедели", "Помещения", "Расписание",
              "Дисциплины", "Сотрудники")
    with TemporaryDirectory() as temp, ZipFile(args.archive) as archive:
        entries = [name for name in archive.namelist() if name.lower().endswith(".mdb")]
        if len(entries) != 1:
            parser.error("В архиве должен быть один файл MDB.")
        database = Path(temp, "schedule.mdb")
        database.write_bytes(archive.read(entries[0]))
        data = {table: export_rows(args.mdb_export, database, table) for table in tables}
    building_rooms = export_rows(args.mdb_export, args.rooms, "uk1_liter_a1a2")

    initialize(args.db)
    with connect(args.db) as db:
        db.execute("BEGIN IMMEDIATE")
        if db.execute("SELECT 1 FROM imports WHERE digest = 'demo'").fetchone():
            parser.error("Укажите другой файл через --db. Этот файл содержит демонстрационные данные.")
        load_legacy(db, data, building_rooms)
        _, count, added = import_book(db, args.book, args.book.name)
    print(f"Архивных занятий: {len(data['Расписание'])}. "
          f"Помещений: {len(data['Помещения']) + len(building_rooms)}. "
          f"Строк нагрузки: {count} ({'загружены' if added else 'уже в базе'}).")


if __name__ == "__main__":
    main()
