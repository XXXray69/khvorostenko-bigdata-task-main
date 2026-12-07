"""Read the cached source records of the schedule workbook's pivot table."""

import hashlib
import json
from xml.etree import ElementTree as ET
from zipfile import BadZipFile, ZipFile


NS = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"
FIELDS = {
    "кафедра": "department",
    "Специальность": "specialty",
    "Курс": "course",
    "ППС": "teacher",
    "часы": "hours",
    "Место обучения": "faculty",
    "дисциплины": "subject",
    "Число студентов": "students",
    "семестр": "semester",
    "Форма обучения": "study_mode",
    "Потоки": "stream",
    "вид аудиторных работ, код внеаудиторных работ": "kind",
}


def _read_xml(archive, path):
    if archive.getinfo(path).file_size > 60 * 1024 * 1024:
        raise ValueError("Кэш сводной таблицы слишком большой.")
    with archive.open(path) as source:
        return ET.parse(source).getroot()


def _value(node, shared=()):
    kind = node.tag.removeprefix(NS)
    if kind == "m":
        return None
    value = node.get("v")
    if kind == "x":
        index = int(value)
        if index < 0:
            raise ValueError("В кэше сводной есть неверная ссылка.")
        return shared[index]
    if kind == "e":
        raise ValueError(f"В кэше сводной есть ошибка Excel ({value}).")
    return value


def read_workbook(source):
    try:
        with ZipFile(source) as archive:
            definitions = sorted(
                name for name in archive.namelist()
                if name.startswith("xl/pivotCache/pivotCacheDefinition")
                and name.endswith(".xml")
            )
            for path in definitions:
                definition = _read_xml(archive, path)
                fields = definition.findall(f"{NS}cacheFields/{NS}cacheField")
                names = [field.attrib["name"] for field in fields]
                if FIELDS.keys() <= set(names):
                    return _read_records(archive, path, definition, fields, names)
    except (BadZipFile, ET.ParseError, KeyError, IndexError, TypeError) as error:
        raise ValueError("Не удалось прочитать сохранённые данные сводной таблицы.") from error
    raise ValueError("В книге нет кэша сводной таблицы с полями учебной нагрузки.")


def _read_records(archive, path, definition, fields, names):
    import posixpath

    directory, filename = posixpath.split(path)
    relations = _read_xml(archive, f"{directory}/_rels/{filename}.rels")
    relation_id = definition.get(
        "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}id"
    )
    targets = [
        item.attrib["Target"] for item in relations
        if item.get("Id") == relation_id and item.get("Type", "").endswith("/pivotCacheRecords")
    ]
    if len(targets) != 1:
        raise ValueError("Книга не содержит сохранённых строк для нужной сводной таблицы.")
    target = targets[0]
    path = target.lstrip("/") if target.startswith("/") else posixpath.normpath(f"{directory}/{target}")
    records = _read_xml(archive, path)
    if not len(records) or len(records) != int(records.get("count", len(records))):
        raise ValueError("Кэш пуст или содержит неполный набор строк.")

    shared = [
        tuple(_value(item) for item in field.findall(f"{NS}sharedItems/*"))
        for field in fields
    ]
    rows = []
    for record in records:
        if len(record) != len(names):
            raise ValueError("Число полей в строке кэша не совпадает с заголовками.")
        original = {
            name: _value(item, items)
            for name, item, items in zip(names, record, shared, strict=True)
        }
        source_json = json.dumps(original, ensure_ascii=False, sort_keys=True)
        rows.append((source_json, *(original[name] for name in FIELDS)))

    # Compare the source rows, so a resave or reorder does not duplicate a batch.
    digest = hashlib.sha256()
    for line in sorted(row[0] for row in rows):
        digest.update(line.encode("utf-8") + b"\n")
    return digest.hexdigest(), rows
