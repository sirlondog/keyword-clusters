"""Собирает data/keywords.json для онлайн-базы ключей из текущих файлов репозитория.

Правила: дубли (в том числе с другим порядком слов) отсеиваются, фразы длиннее 7 слов
отбрасываются. Фраза попадает максимум в один кластер — по первому файлу, где встретилась.
"""
import csv
import json
import re
import sys
from datetime import date
from pathlib import Path

import openpyxl

ROOT = Path(__file__).resolve().parent.parent
TODAY = date.today().isoformat()
MAX_WORDS = 7

sys.stdout.reconfigure(encoding="utf-8")


def norm(phrase):
    clean = re.sub(r"\s+", " ", str(phrase or "")).strip()
    tokens = clean.lower().replace("ё", "е").split(" ")
    main = [re.sub(r'[!+"\[\]()]', "", t) for t in tokens if t and not t.startswith("-")]
    main = [t for t in main if t]
    return clean, " ".join(sorted(main)), len(main)


def to_int(v):
    try:
        return int(v)
    except (TypeError, ValueError):
        return None


def read_csv(name):
    with open(ROOT / name, encoding="utf-8-sig", newline="") as f:
        for row in csv.DictReader(f, delimiter=";"):
            yield row.get("Фраза"), to_int(row.get("Вхождений"))


def read_xlsx(name):
    wb = openpyxl.load_workbook(ROOT / name, read_only=True)
    for ws in wb.worksheets:
        rows = ws.iter_rows(values_only=True)
        header = next(rows, None)
        if not header or "Фраза" not in header:
            continue
        i_p, i_f = header.index("Фраза"), header.index("Вхождений")
        for r in rows:
            yield r[i_p], to_int(r[i_f])


clusters = [
    {"id": "c_sborke", "name": "Компьютер в сборке"},
    {"id": "c_sobrat", "name": "Собрать компьютер"},
    {"id": "c_kupit", "name": "Купить компьютер"},
]

sources = [
    ("c_sborke", read_csv("sborke-phrases.csv")),
    ("c_sobrat", read_xlsx("sobrat-frazy.xlsx")),
    ("c_kupit", read_xlsx("kupit-frazy.xlsx")),
    (None, read_csv("transactional-phrases.csv")),
    (None, read_csv("sbor-phrases.csv")),
]

keywords, index = [], {}
stats = {"added": 0, "dup": 0, "long": 0}
for cluster, rows in sources:
    for phrase, freq in rows:
        clean, key, words = norm(phrase)
        if not key:
            continue
        if words > MAX_WORDS:
            stats["long"] += 1
            continue
        if key in index:
            stats["dup"] += 1
            kw = index[key]
            if freq and (kw.get("f") or 0) < freq:
                kw["f"] = freq
            continue
        kw = {"p": clean, "s": 0, "d": TODAY}
        if freq:
            kw["f"] = freq
        if cluster:
            kw["c"] = cluster
        index[key] = kw
        keywords.append(kw)
        stats["added"] += 1

minus_items, seen = [], set()
for line in (ROOT / "minus-words.txt").read_text(encoding="utf-8").splitlines():
    line = line.strip()
    if line and not line.startswith("#") and line.lower() not in seen:
        seen.add(line.lower())
        minus_items.append({"p": line, "s": 0, "d": TODAY})

db = {
    "version": 1,
    "clusters": clusters,
    "lists": [
        {
            "id": "l_minus",
            "name": "Минус-слова",
            "purpose": "Минус-слова: самостоятельная сборка, инструкции, обучение (из minus-words.txt)",
            "items": minus_items,
        }
    ],
    "keywords": keywords,
}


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
        f'  "version":{db["version"]},\n'
        f'  "clusters":{arr(db["clusters"], 4)},\n'
        f'  "lists":{lists_text},\n'
        f'  "keywords":{arr(db["keywords"], 4)}\n'
        "}\n"
    )


out = ROOT / "data" / "keywords.json"
out.parent.mkdir(exist_ok=True)
text = dump(db)
json.loads(text)
out.write_text(text, encoding="utf-8")

by_cluster = {c["id"]: 0 for c in clusters}
for kw in keywords:
    if kw.get("c"):
        by_cluster[kw["c"]] += 1
print(f"Фраз в базе: {len(keywords)}; дублей отсеяно: {stats['dup']}; длиннее {MAX_WORDS} слов: {stats['long']}")
for c in clusters:
    print(f"  {c['name']}: {by_cluster[c['id']]}")
print(f"  без кластера: {sum(1 for k in keywords if not k.get('c'))}")
print(f"Минус-слов: {len(minus_items)}")
