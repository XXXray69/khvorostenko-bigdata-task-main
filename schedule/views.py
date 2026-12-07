from html import escape
from urllib.parse import urlencode

from .storage import SCHEDULE_SELECT


PAGE_SIZE = 30


def h(value):
    return escape(str(value if value is not None else ""))


def shown(value):
    return h(value) if value is not None and value != "" else "—"


def url(path, **values):
    return h(path + "?" + urlencode({k: v for k, v in values.items() if v not in (None, "")}))


def options(rows, selected, placeholder=None):
    result = f'<option value="">{h(placeholder)}</option>' if placeholder else ""
    for key, label in rows:
        mark = " selected" if str(key) == str(selected) else ""
        result += f'<option value="{h(key)}"{mark}>{h(label)}</option>'
    return result


def layout(title, current, body, notice="", error=""):
    links = (
        ("/load", "Учебная нагрузка"),
        ("/schedule", "Расписание"),
        ("/rooms", "Аудитории"),
        ("/import", "Импорт Excel"),
    )
    nav = "".join(
        f'<a href="{path}" {"aria-current=page" if current == path else ""}>{name}</a>'
        for path, name in links
    )
    message = (
        f'<p class="message error" role="alert">{h(error)}</p>' if error
        else f'<p class="message" role="status">{h(notice)}</p>' if notice else ""
    )
    return f"""<!doctype html>
<html lang="ru"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>{h(title)} · Расписание</title><link rel="stylesheet" href="/style.css"></head>
<body><aside><a class="brand" href="/load"><span class="brand-icon" aria-hidden="true"></span>
Учебное расписание</a><nav aria-label="Разделы">{nav}</nav></aside>
<main><header><h1>{h(title)}</h1></header>{message}{body}</main></body></html>"""


def token_field(token):
    return f'<input type="hidden" name="token" value="{h(token)}">'


def table(headers, rows, empty):
    if not rows:
        return f'<p class="empty">{h(empty)}</p>'
    headings = "".join(f'<th scope="col">{h(label)}</th>' for label in headers)
    body = "".join(f'<tr>{"".join(f"<td>{value}</td>" for value in row)}</tr>' for row in rows)
    return f'<div class="table-wrap"><table><thead><tr>{headings}</tr></thead><tbody>{body}</tbody></table></div>'


def batch_selector(db, batch_id):
    data = db.execute("SELECT id, filename, imported_at FROM imports ORDER BY id DESC")
    return options(((r["id"], f'№ {r["id"]} · {r["filename"]} · {r["imported_at"][:10]}')
                    for r in data), batch_id)


def paginate(path, page, last_page, **params):
    links = []
    if page > 1:
        links.append(f'<a href="{url(path, page=page - 1, **params)}">← Назад</a>')
    if page < last_page:
        links.append(f'<a href="{url(path, page=page + 1, **params)}">Далее →</a>')
    return f'<div class="pagination"><span>Страница {page} из {last_page}</span>{"".join(links)}</div>'


def workload_page(db, batch_id, q, faculty, semester, page):
    if batch_id is None:
        return '<p class="empty">Загрузите книгу на странице <a href="/import">«Импорт Excel»</a>.</p>'
    params = (batch_id, q.casefold(), faculty, faculty, semester, semester)
    predicate = """
        w.import_id = ?
        AND instr(fold(coalesce(w.subject, '') || ' ' || coalesce(w.teacher, '') ||
                       ' ' || coalesce(w.specialty, '')), ?) > 0
        AND (? = '' OR w.faculty = ?) AND (? = '' OR w.semester = ?)
    """
    total = db.execute(f"SELECT count(*) FROM workload w WHERE {predicate}", params).fetchone()[0]
    pages = max(1, (total + PAGE_SIZE - 1) // PAGE_SIZE)
    page = min(page, pages)
    results = db.execute(
        f"""SELECT w.*, (SELECT count(*) FROM lessons WHERE workload_id = w.id) AS assigned
            FROM workload w WHERE {predicate} ORDER BY id LIMIT ? OFFSET ?""",
        (*params, PAGE_SIZE, (page - 1) * PAGE_SIZE),
    )
    faculty_options = options(db.execute(
        "SELECT DISTINCT faculty, faculty FROM workload WHERE import_id = ? AND faculty <> '' ORDER BY faculty",
        (batch_id,),
    ), faculty, "Все")
    semester_options = options(db.execute(
        "SELECT DISTINCT semester, semester FROM workload WHERE import_id = ? AND semester <> '' ORDER BY semester",
        (batch_id,),
    ), semester, "Все")
    rows = []
    for r in results:
        assigned = f'<small>В расписании: {r["assigned"]}</small>' if r["assigned"] else ""
        rows.append((
            f'<strong>{shown(r["subject"])}</strong><small>{shown(r["specialty"])}</small>',
            shown(r["teacher"]), f'{shown(r["faculty"])}<small>Семестр {shown(r["semester"])}</small>',
            shown(r["kind"]), shown(r["hours"]),
            f'<a class="inline-action" href="/lesson?work={r["id"]}">Назначить</a>{assigned}',
        ))
    return f"""<form class="filters" action="/load" method="get">
<label class="wide">Загрузка<select name="batch">{batch_selector(db, batch_id)}</select></label>
<label class="wide">Поиск<input name="q" value="{h(q)}" placeholder="Дисциплина, преподаватель, специальность"></label>
<label>Место обучения<select name="faculty">{faculty_options}</select></label>
<label>Семестр<select name="semester">{semester_options}</select></label><button>Найти</button></form>
<div class="section-title"><h2>Строки нагрузки</h2><span>{total:,} найдено</span></div>
{table(("Дисциплина", "Преподаватель", "Место обучения", "Вид работы", "Часы", "Действие"),
        rows, "По этим фильтрам строк нет.")}
{paginate("/load", page, pages, batch=batch_id, q=q, faculty=faculty, semester=semester)}"""


def room_label(number, building):
    return f'{number} · {building}' if building else str(number)


def schedule_page(db, batch_id, q, archived):
    if archived:
        results = db.execute(
            """SELECT a.*, d.name AS day, s.number AS slot, s.starts, s.ends,
                      g.name AS group_name, r.number AS room, r.building
               FROM legacy_schedule a LEFT JOIN weekdays d ON d.id = a.day_id
               LEFT JOIN slots s ON s.id = a.slot_id
               LEFT JOIN legacy_groups g ON g.id = a.group_id
               LEFT JOIN rooms r ON r.id = a.room_id
               WHERE instr(fold(coalesce(a.subject, '') || ' ' || coalesce(a.teacher, '') ||
                                 ' ' || coalesce(g.name, '') || ' ' || coalesce(r.number, '')), ?) > 0
               ORDER BY a.day_id IS NULL, a.day_id, s.number IS NULL, s.number, a.id""",
            (q.casefold(),),
        )
    else:
        results = db.execute(
            SCHEDULE_SELECT + """
            WHERE w.import_id = ?
              AND instr(fold(coalesce(w.subject, '') || ' ' || coalesce(w.teacher, '') ||
                             ' ' || lessons.group_name || ' ' || r.number), ?) > 0
            ORDER BY w.semester, d.id, s.number, lessons.group_name""",
            (batch_id, q.casefold()),
        )
    rows = []
    for r in results:
        time = f'{r["starts"]}–{r["ends"]}' if r["starts"] else ""
        values = (
            f'<strong>{shown(r["day"])}</strong><small>{shown(r["slot"])} пара · {shown(time)}</small>'
            if time else shown(r["day"]),
            f'<strong>{shown(r["subject"])}</strong><small>{shown(r["kind"])}</small>',
            shown(r["teacher"]), shown(r["group_name"]),
            h(room_label(r["room"], r["building"])) if r["room"] else "—", shown(r["semester"]),
        )
        if archived:
            rows.append((*values, shown(r["source_date"])))
        else:
            rows.append((*values, f'<a class="inline-action" href="/lesson?id={r["id"]}">Изменить</a>'))
    batch = (f'<label class="wide">Загрузка<select name="batch">{batch_selector(db, batch_id)}</select></label>'
             if not archived and batch_id else "")
    archive_value = "1" if archived else "0"
    last_header = "Дата в Access" if archived else "Действие"
    main_current = 'aria-current="page"' if not archived else ""
    archive_current = 'aria-current="page"' if archived else ""
    empty = "По этим фильтрам занятий нет." if q or archived else "Назначьте первое занятие из учебной нагрузки."
    add_link = ('<a class="button secondary" href="/load">Открыть учебную нагрузку</a>'
                if not rows and not q and not archived else "")
    return f"""<nav class="tabs" aria-label="Вид расписания"><a {main_current} href="/schedule">Текущее</a>
<a {archive_current} href="/schedule?archive=1">Архив Access</a></nav>
<form class="filters" action="/schedule" method="get">
<input type="hidden" name="archive" value="{archive_value}">{batch}
<label class="wide">Поиск<input name="q" value="{h(q)}" placeholder="Группа, преподаватель, дисциплина, кабинет"></label>
<button>Найти</button></form>
<div class="section-title"><h2>Занятия</h2><span>{len(rows)} найдено</span></div>
{table(("День и пара", "Дисциплина", "Преподаватель", "Группа", "Аудитория", "Семестр", last_header), rows, empty)}
{add_link}"""


def lesson_page(db, work, lesson, token, values):
    day_options = options(db.execute("SELECT id, name FROM weekdays ORDER BY id"), values.get("day"), "Выберите день")
    slot_options = options((
        (r["id"], f'{r["number"]} · {r["starts"]}–{r["ends"]}')
        for r in db.execute("SELECT * FROM slots ORDER BY number")
    ), values.get("slot"), "Выберите пару")
    room_options = options((
        (r["id"], room_label(r["number"], r["building"]) + (f' · {r["seats"]} мест' if r["seats"] else ""))
        for r in db.execute("SELECT * FROM rooms WHERE is_teaching = 1 ORDER BY number, building")
    ), values.get("room"), "Выберите аудиторию")
    lesson_id = lesson["id"] if lesson else ""
    remove = (
        f'<form class="remove" method="post" action="/lesson/delete">{token_field(token)}'
        f'<input type="hidden" name="id" value="{lesson_id}"><button class="danger">Удалить занятие</button></form>'
        if lesson else ""
    )
    return f"""<section class="card form-card">
<p class="back"><a href="{url("/schedule" if lesson else "/load", batch=work["import_id"])}">← Назад</a></p>
<h2>{shown(work["subject"])}</h2><p>{shown(work["teacher"])} · {shown(work["kind"])}
· семестр {shown(work["semester"])}</p><p>{shown(work["specialty"])} · {shown(work["students"])} студентов</p>
<form class="edit-form" method="post" action="/lesson">
{token_field(token)}
<input type="hidden" name="work" value="{work["id"]}">
<input type="hidden" name="id" value="{lesson_id}">
<label>Группа<input required name="group" maxlength="80" value="{h(values.get("group"))}"></label>
<label>День недели<select required name="day">{day_options}</select></label>
<label>Пара<select required name="slot">{slot_options}</select></label>
<label>Аудитория<select required name="room">{room_options}</select></label>
<div class="actions"><button>Сохранить занятие</button></div></form>{remove}</section>"""


def rooms_page(db, q, all_rooms):
    results = db.execute(
        """SELECT * FROM rooms WHERE (? OR is_teaching)
        AND instr(fold(number || ' ' || coalesce(name, '') || ' ' || coalesce(category, '') ||
                       ' ' || coalesce(building, '')), ?) > 0 ORDER BY number, building""",
        (all_rooms, q.casefold()),
    )
    rows = []
    for r in results:
        details = f'<details><summary>Оснащение</summary><p>{h(r["equipment"])}</p></details>' if r["equipment"] else ""
        rows.append((
            f'<strong>{shown(r["number"])}</strong>', shown(r["name"]),
            shown(r["building"]), shown(r["floor"]), shown(r["seats"]),
            f'{shown(r["source"])}{details}',
        ))
    checked = "checked" if all_rooms else ""
    return f"""<form class="filters" action="/rooms" method="get">
<label class="wide">Поиск<input name="q" value="{h(q)}" placeholder="Номер, название, корпус"></label>
<label class="checkbox"><input type="checkbox" name="all" value="1" {checked}> Все помещения</label>
<button>Найти</button></form>
<div class="section-title"><h2>Справочник</h2><span>{len(rows)} найдено</span></div>
{table(("Номер", "Наименование", "Корпус", "Этаж", "Места", "Источник"), rows, "Помещения не найдены.")}"""


def import_page(db, token):
    imports = db.execute("SELECT * FROM imports ORDER BY id DESC")
    rows = [(shown(r["id"]), shown(r["filename"]), shown(r["imported_at"]),
             shown(r["row_count"]), f'<a href="/load?batch={r["id"]}">Открыть</a>') for r in imports]
    return f"""<section class="card form-card">
<h2>Загрузить книгу Excel</h2>
<p>Выберите файл .xlsx с сохранённой сводной таблицей учебной нагрузки.</p>
<form class="upload" action="/import" method="post" enctype="multipart/form-data">
{token_field(token)}
<label>Книга Excel<input required type="file" name="book" accept=".xlsx"></label><button>Импортировать</button>
</form></section>
<div class="section-title"><h2>История загрузок</h2></div>
{table(("№", "Файл", "Время UTC", "Строки", "Действие"), rows, "Загрузок пока нет.")}"""
