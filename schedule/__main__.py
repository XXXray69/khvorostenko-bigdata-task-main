import argparse
import io
import secrets
from email import policy
from email.parser import BytesParser
from http import HTTPStatus
from pathlib import Path
from urllib.parse import parse_qs, urlencode
from wsgiref.simple_server import make_server

from . import views
from .demo import create_demo
from .storage import DEFAULT_DB, connect, import_book, initialize, save_lesson


MAX_UPLOAD = 30 * 1024 * 1024
STYLE = Path(__file__).with_name("style.css")
NOTICES = {
    "imported": "Книга загружена.",
    "existing": "Эти данные уже были загружены. Дубликаты не созданы.",
    "saved": "Занятие сохранено.",
    "deleted": "Занятие удалено.",
}


def first_values(query):
    return {key: values[0] for key, values in parse_qs(query, keep_blank_values=True).items()}


def number(value, default=None):
    try:
        parsed = int(value)
    except (ValueError, TypeError):
        return default
    return parsed if 0 < parsed < 2**63 else default


def body_bytes(environ):
    length = number(environ.get("CONTENT_LENGTH"), 0)
    if not length:
        raise ValueError("Форма не содержит данных.")
    if length > MAX_UPLOAD:
        raise ValueError("Размер загрузки превышает 30 МБ.")
    return environ["wsgi.input"].read(length)


def upload_fields(environ):
    content_type = environ.get("CONTENT_TYPE", "")
    if not content_type.startswith("multipart/form-data;") or "\n" in content_type or "\r" in content_type:
        raise ValueError("Выберите книгу Excel в форме импорта.")
    request = BytesParser(policy=policy.default).parsebytes(
        f"Content-Type: {content_type}\r\n\r\n".encode("ascii") + body_bytes(environ)
    )
    fields = {}
    for part in request.iter_parts():
        name = part.get_param("name", header="content-disposition")
        if name == "token":
            fields["token"] = part.get_content()
        if name == "book" and part.get_filename():
            filename = part.get_filename().replace("\\", "/").rsplit("/", 1)[-1]
            fields["book"] = (filename, part.get_payload(decode=True))
    return fields


def response(start, body, status=200, content_type="text/html; charset=utf-8", headers=()):
    encoded = body.encode("utf-8")
    start(f"{status} {HTTPStatus(status).phrase}", [
        ("Content-Type", content_type), ("Content-Length", str(len(encoded))),
        ("Cache-Control", "no-store"), ("X-Content-Type-Options", "nosniff"),
        ("Content-Security-Policy", "default-src 'self'; frame-ancestors 'none'; form-action 'self'"),
        *headers,
    ])
    return [encoded]


def redirect(start, path, **params):
    destination = path + ("?" + urlencode(params) if params else "")
    return response(start, "", status=303, headers=[("Location", destination)])


class Application:
    def __init__(self, path, port):
        self.path = path
        self.token = secrets.token_urlsafe(32)
        self.hosts = {f"127.0.0.1:{port}", f"localhost:{port}"}

    def __call__(self, environ, start):
        if environ.get("HTTP_HOST") not in self.hosts:
            return response(start, "Откройте приложение по локальному адресу.", 403)
        path, method = environ["PATH_INFO"], environ["REQUEST_METHOD"]
        if path == "/style.css" and method == "GET":
            return response(start, STYLE.read_text(encoding="utf-8"), content_type="text/css; charset=utf-8")
        if method not in {"GET", "POST"}:
            return response(start, "Метод не поддерживается.", 405)
        if method == "GET" and path == "/":
            return redirect(start, "/load")

        with connect(self.path) as db:
            db.create_function("fold", 1, str.casefold, deterministic=True)
            if method == "POST":
                return self.post(db, environ, start, path)
            return self.get(db, environ, start, path)

    def get(self, db, environ, start, path):
        params = first_values(environ.get("QUERY_STRING", ""))
        query = params.get("q", "").strip()[:160]
        batch_id = number(params.get("batch"))
        if not batch_id or not db.execute("SELECT 1 FROM imports WHERE id = ?", (batch_id,)).fetchone():
            batch_id = db.execute("SELECT max(id) FROM imports").fetchone()[0]
        notice = NOTICES.get(params.get("notice"), "")
        if path == "/load":
            title = "Учебная нагрузка"
            body = views.workload_page(
                db, batch_id, query, params.get("faculty", ""), params.get("semester", ""),
                number(params.get("page"), 1),
            )
        elif path == "/schedule":
            title = "Расписание"
            body = views.schedule_page(db, batch_id, query, params.get("archive") == "1")
        elif path == "/rooms":
            title = "Аудитории"
            body = views.rooms_page(db, query, params.get("all") == "1")
        elif path == "/import":
            title = "Импорт Excel"
            body = views.import_page(db, self.token)
        elif path == "/lesson":
            return self.lesson_form(db, start, number(params.get("work")), number(params.get("id")))
        else:
            return response(start, views.layout("Страница не найдена", "", ""), 404)
        return response(start, views.layout(title, path, body, notice=notice))

    def lesson_form(self, db, start, work_id, lesson_id, values=None, error=""):
        lesson = None
        if lesson_id:
            lesson = db.execute("SELECT * FROM lessons WHERE id = ?", (lesson_id,)).fetchone()
            if not lesson:
                return response(start, views.layout("Занятие не найдено", "/schedule", ""), 404)
            work_id = lesson["workload_id"]
            if values is None:
                values = {
                    "day": lesson["day_id"], "slot": lesson["slot_id"],
                    "room": lesson["room_id"], "group": lesson["group_name"],
                }
        work = db.execute("SELECT * FROM workload WHERE id = ?", (work_id,)).fetchone()
        if not work:
            return response(start, views.layout("Строка нагрузки не найдена", "/load", ""), 404)
        title = "Изменить занятие" if lesson else "Назначить занятие"
        body = views.lesson_page(db, work, lesson, self.token, values or {})
        return response(start, views.layout(title, "/schedule", body, error=error), 400 if error else 200)

    def post(self, db, environ, start, path):
        fields = {}
        try:
            if path not in {"/import", "/lesson", "/lesson/delete"}:
                return response(start, views.layout("Страница не найдена", "", ""), 404)
            fields = (
                upload_fields(environ) if path == "/import"
                else first_values(body_bytes(environ).decode("utf-8"))
            )
            token = fields.get("token", "").encode("utf-8")
            if not secrets.compare_digest(token, self.token.encode("ascii")):
                return response(start, views.layout("Откройте форму заново", "", ""), 403)
            if path == "/import":
                filename, data = fields.get("book", ("", None))
                if not data or not filename.lower().endswith(".xlsx"):
                    raise ValueError("Выберите файл .xlsx.")
                batch_id, _, added = import_book(db, io.BytesIO(data), filename)
                return redirect(start, "/load", batch=batch_id, notice="imported" if added else "existing")
            if path == "/lesson/delete":
                lesson_id = number(fields.get("id"))
                lesson = db.execute(
                    "SELECT w.import_id FROM lessons l JOIN workload w ON w.id = l.workload_id WHERE l.id = ?",
                    (lesson_id,),
                ).fetchone()
                if not lesson:
                    return response(start, views.layout("Занятие не найдено", "/schedule", ""), 404)
                db.execute("DELETE FROM lessons WHERE id = ?", (lesson_id,))
                return redirect(start, "/schedule", batch=lesson["import_id"], notice="deleted")
            batch_id = save_lesson(
                db, number(fields.get("work")), number(fields.get("day")), number(fields.get("slot")),
                number(fields.get("room")), fields.get("group", ""), number(fields.get("id")),
            )
            return redirect(start, "/schedule", batch=batch_id, notice="saved")
        except ValueError as error:
            db.rollback()
            if path == "/lesson" and (fields.get("work") or fields.get("id")):
                return self.lesson_form(
                    db, start, number(fields.get("work")), number(fields.get("id")), fields, str(error),
                )
            body = views.import_page(db, self.token) if path == "/import" else ""
            return response(start, views.layout("Импорт Excel", path, body, error=str(error)), 400)


def main():
    parser = argparse.ArgumentParser(description="Локальное учебное расписание")
    parser.add_argument("--db", type=Path, help="существующий файл SQLite")
    parser.add_argument("--port", type=int, default=8765)
    args = parser.parse_args()
    if not 1 <= args.port <= 65535:
        parser.error("Порт должен быть от 1 до 65535.")
    path = args.db or DEFAULT_DB
    if path.is_file():
        initialize(path)
    elif args.db is None:
        create_demo(path)
    else:
        parser.error(f"База {path} не найдена. См. инструкцию в README.md.")
    app = Application(path, args.port)
    with make_server("127.0.0.1", args.port, app) as server:
        print(f"Расписание открыто по адресу http://127.0.0.1:{args.port}", flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass


if __name__ == "__main__":
    main()
