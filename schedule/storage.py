import sqlite3
from contextlib import contextmanager
from pathlib import Path

from .workbook import FIELDS, read_workbook


DEFAULT_DB = Path(__file__).resolve().parent.parent / "raspisanie.sqlite3"

SCHEMA = """
CREATE TABLE IF NOT EXISTS rooms (
    id INTEGER PRIMARY KEY,
    source TEXT NOT NULL,
    source_key TEXT NOT NULL,
    number TEXT NOT NULL,
    building TEXT,
    name TEXT,
    category TEXT,
    floor INTEGER,
    seats INTEGER,
    equipment TEXT,
    is_teaching INTEGER NOT NULL CHECK (is_teaching IN (0, 1)),
    UNIQUE (source, source_key)
);
CREATE TABLE IF NOT EXISTS weekdays (
    id INTEGER PRIMARY KEY,
    name TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS slots (
    id INTEGER PRIMARY KEY,
    number INTEGER NOT NULL,
    starts TEXT NOT NULL,
    ends TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS legacy_groups (
    id INTEGER PRIMARY KEY,
    name TEXT,
    entry_year INTEGER,
    number INTEGER
);
CREATE TABLE IF NOT EXISTS legacy_schedule (
    id INTEGER PRIMARY KEY,
    semester TEXT,
    day_id INTEGER REFERENCES weekdays,
    slot_id INTEGER REFERENCES slots,
    group_id INTEGER REFERENCES legacy_groups,
    subject TEXT,
    teacher TEXT,
    kind TEXT,
    room_id INTEGER REFERENCES rooms,
    source_date TEXT
);
CREATE TABLE IF NOT EXISTS imports (
    id INTEGER PRIMARY KEY,
    digest TEXT NOT NULL UNIQUE,
    filename TEXT NOT NULL,
    imported_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    row_count INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS workload (
    id INTEGER PRIMARY KEY,
    import_id INTEGER NOT NULL REFERENCES imports,
    source_json TEXT NOT NULL,
    department TEXT, specialty TEXT, course TEXT, teacher TEXT, hours REAL,
    faculty TEXT, subject TEXT, students INTEGER, semester TEXT, study_mode TEXT,
    stream TEXT, kind TEXT
);
CREATE INDEX IF NOT EXISTS workload_filters ON workload(import_id, semester, faculty, id);
CREATE TABLE IF NOT EXISTS lessons (
    id INTEGER PRIMARY KEY,
    workload_id INTEGER NOT NULL REFERENCES workload,
    day_id INTEGER NOT NULL REFERENCES weekdays,
    slot_id INTEGER NOT NULL REFERENCES slots,
    room_id INTEGER NOT NULL REFERENCES rooms,
    group_name TEXT NOT NULL,
    group_key TEXT NOT NULL,
    teacher_key TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS lesson_workload ON lessons(workload_id);
CREATE INDEX IF NOT EXISTS lesson_times ON lessons(day_id, slot_id);
"""

SCHEDULE_SELECT = """
SELECT lessons.*, w.subject, w.teacher, w.kind, w.semester, w.import_id,
       d.name AS day, s.number AS slot, s.starts, s.ends,
       r.number AS room, r.building
FROM lessons JOIN workload w ON w.id = lessons.workload_id
JOIN weekdays d ON d.id = lessons.day_id
JOIN slots s ON s.id = lessons.slot_id
JOIN rooms r ON r.id = lessons.room_id
"""


@contextmanager
def connect(path):
    db = sqlite3.connect(path)
    db.row_factory = sqlite3.Row
    db.execute("PRAGMA foreign_keys = ON")
    try:
        with db:
            yield db
    finally:
        db.close()


def initialize(path):
    with connect(path) as db:
        db.executescript(SCHEMA)


def import_book(db, source, filename):
    digest, rows = read_workbook(source)
    if not db.in_transaction:
        db.execute("BEGIN IMMEDIATE")
    previous = db.execute("SELECT id, row_count FROM imports WHERE digest = ?", (digest,)).fetchone()
    if previous:
        return previous["id"], previous["row_count"], False
    import_id = db.execute(
        "INSERT INTO imports(digest, filename, row_count) VALUES (?, ?, ?)",
        (digest, filename, len(rows)),
    ).lastrowid
    columns = ", ".join(FIELDS.values())
    placeholders = ", ".join("?" for _ in range(len(FIELDS) + 2))
    db.executemany(
        f"INSERT INTO workload(import_id, source_json, {columns}) VALUES ({placeholders})",
        ((import_id, *row) for row in rows),
    )
    return import_id, len(rows), True


def save_lesson(db, work_id, day_id, slot_id, room_id, group_name, lesson_id=None):
    group_name = " ".join(group_name.split())
    if not group_name or len(group_name) > 80:
        raise ValueError("Укажите группу. Максимум 80 символов.")
    db.execute("BEGIN IMMEDIATE")
    work = db.execute("SELECT * FROM workload WHERE id = ?", (work_id,)).fetchone()
    if not work:
        raise ValueError("Строка учебной нагрузки не найдена.")
    for sql, value in (
        ("SELECT 1 FROM weekdays WHERE id = ?", day_id),
        ("SELECT 1 FROM slots WHERE id = ?", slot_id),
        ("SELECT 1 FROM rooms WHERE id = ? AND is_teaching = 1", room_id),
    ):
        if not db.execute(sql, (value,)).fetchone():
            raise ValueError("Выберите день, пару и учебное помещение из списков.")
    if lesson_id and not db.execute(
        "SELECT 1 FROM lessons WHERE id = ? AND workload_id = ?", (lesson_id, work_id)
    ).fetchone():
        raise ValueError("Занятие уже удалено или относится к другой строке нагрузки.")
    group_key = group_name.casefold()
    teacher_key = " ".join((work["teacher"] or "").split()).casefold()
    conflicts = db.execute(
        """
        SELECT l.room_id, l.group_key, l.teacher_key
        FROM lessons l JOIN workload w ON w.id = l.workload_id
        WHERE w.import_id = ? AND w.semester IS ? AND l.day_id = ? AND l.slot_id = ?
          AND l.id IS NOT ?
        """,
        (work["import_id"], work["semester"], day_id, slot_id, lesson_id),
    )
    for conflict in conflicts:
        if conflict["room_id"] == room_id:
            raise ValueError("В это время аудитория уже занята.")
        if teacher_key and conflict["teacher_key"] == teacher_key:
            raise ValueError("У преподавателя уже есть занятие в это время.")
        if conflict["group_key"] == group_key:
            raise ValueError("У группы уже есть занятие в это время.")

    values = (day_id, slot_id, room_id, group_name, group_key, teacher_key)
    if lesson_id:
        db.execute(
            """UPDATE lessons SET day_id = ?, slot_id = ?, room_id = ?, group_name = ?,
               group_key = ?, teacher_key = ? WHERE id = ?""",
            (*values, lesson_id),
        )
    else:
        db.execute(
            """INSERT INTO lessons(day_id, slot_id, room_id, group_name, group_key,
               teacher_key, workload_id) VALUES (?, ?, ?, ?, ?, ?, ?)""",
            (*values, work_id),
        )
    return work["import_id"]
