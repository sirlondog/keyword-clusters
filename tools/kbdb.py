"""Общие функции для data/keywords.json: нормализация фраз и запись в том же формате, что и сайт."""
import json
import re


def norm(phrase):
    """Возвращает (очищенная фраза, ключ для поиска дублей, число слов).

    Ключ — отсортированные слова без операторов Директа и минус-слов, в нижнем регистре, ё→е.
    Должна совпадать с norm() в app.js сайта.
    """
    clean = re.sub(r"\s+", " ", str(phrase or "")).strip()
    tokens = clean.lower().replace("ё", "е").split(" ")
    main = [re.sub(r'[!+"\[\]()]', "", t) for t in tokens if t and not t.startswith("-")]
    main = [t for t in main if t]
    return clean, " ".join(sorted(main)), len(main)


def load(path):
    return json.loads(path.read_text(encoding="utf-8"))


def dump(db):
    """Одна фраза на строку — чтобы диффы в git были читаемыми (тот же формат пишет сайт)."""
    def j(v):
        return json.dumps(v, ensure_ascii=False, separators=(",", ":"))

    def arr(items, indent):
        if not items:
            return "[]"
        pad = " " * indent
        return "[\n" + ",\n".join(pad + j(x) for x in items) + "\n" + " " * (indent - 2) + "]"

    lists = [
        '    {"id":%s,"name":%s,"purpose":%s,"items":%s}'
        % (j(l["id"]), j(l["name"]), j(l.get("purpose", "")), arr(l["items"], 6))
        for l in db["lists"]
    ]
    lists_text = "[\n" + ",\n".join(lists) + "\n  ]" if lists else "[]"
    return (
        "{\n"
        f'  "version":{db.get("version", 1)},\n'
        f'  "clusters":{arr(db["clusters"], 4)},\n'
        f'  "lists":{lists_text},\n'
        f'  "keywords":{arr(db["keywords"], 4)}\n'
        "}\n"
    )
