import json

from .storage import connect, initialize
from .workbook import FIELDS


def create_demo(path):
    initialize(path)
    with connect(path) as db:
        db.execute("BEGIN IMMEDIATE")
        if db.execute("SELECT 1 FROM imports LIMIT 1").fetchone():
            return
        days = ("Понедельник", "Вторник", "Среда", "Четверг", "Пятница", "Суббота", "Воскресенье")
        db.executemany("INSERT INTO weekdays VALUES (?, ?)", enumerate(days, 1))
        times = (("08:00", "09:35"), ("09:45", "11:20"), ("12:20", "13:55"),
                 ("14:05", "15:40"), ("15:50", "17:25"), ("17:45", "19:20"))
        db.executemany(
            "INSERT INTO slots VALUES (?, ?, ?, ?)",
            ((i, i, start, end) for i, (start, end) in enumerate(times, 1)),
        )
        db.executemany(
            """INSERT INTO rooms(source, source_key, number, name, building, seats, is_teaching)
               VALUES ('Демо', ?, ?, ?, ?, ?, 1)""",
            (
                ("A201", "201", "Лекционная аудитория", "Корпус А", 80),
                ("A316", "316", "Компьютерный класс", "Корпус А", 24),
                ("B103", "103", "Учебная аудитория", "Корпус Б", 32),
            ),
        )
        samples = (
            ("Базы данных", "Преподаватель 1", "лек", 32, 24),
            ("Базы данных", "Преподаватель 1", "лаб", 16, 24),
            ("Прикладная статистика", "Преподаватель 2", "пр", 24, 28),
            ("Введение в программирование", "Преподаватель 3", "лаб", 32, 22),
        )
        batch_id = db.execute(
            "INSERT INTO imports(digest, filename, row_count) VALUES ('demo', 'Демонстрационные данные', ?)",
            (len(samples),),
        ).lastrowid
        for subject, teacher, kind, hours, students in samples:
            row = {
                "department": "Кафедра информатики", "specialty": "Информатика", "course": "2",
                "teacher": teacher, "hours": hours, "faculty": "Демо", "subject": subject,
                "students": students, "semester": "1", "study_mode": "оч", "stream": "1", "kind": kind,
            }
            original = {name: row[column] for name, column in FIELDS.items()}
            columns = ", ".join(FIELDS.values())
            placeholders = ", ".join("?" for _ in range(len(FIELDS) + 2))
            db.execute(
                f"INSERT INTO workload(import_id, source_json, {columns}) VALUES ({placeholders})",
                (batch_id, json.dumps(original, ensure_ascii=False), *(row[key] for key in FIELDS.values())),
            )
