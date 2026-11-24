"""Сбор частотности Яндекс Wordstat через XMLRiver для онлайн-базы ключей.

Запускается GitHub Actions, когда сайт записывает задание в data/wordstat-job.json.
Результаты пишутся в поле "w" фраз в data/keywords.json:
    {"b": базовая, "q": фразовая "…", "e": точная "!…", "r": регион, "d": дата сбора}

Промежуточные результаты коммитятся пачками — сайт показывает по ним прогресс,
а если сбор прервётся, уже собранное не потеряется.

Переменные окружения: XMLRIVER_USER, XMLRIVER_KEY, THREADS (по умолчанию 5), BATCH (250).
Запуск с --fail помечает зависшее задание как завершённое с ошибкой.
"""
import json
import os
import re
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timezone
from pathlib import Path

from kbdb import dump, load, norm

ROOT = Path(__file__).resolve().parent.parent
DB_PATH = ROOT / "data" / "keywords.json"
JOB_PATH = ROOT / "data" / "wordstat-job.json"
API = "https://xmlriver.com/wordstat/new/json"
BRANCH = os.environ.get("BRANCH", "main")
THREADS = int(os.environ.get("THREADS", "5"))
BATCH = int(os.environ.get("BATCH", "250"))

RETRY_CODES = {101, 110, 115, 500}
SKIP_CODES = {2, 400}

sys.stdout.reconfigure(encoding="utf-8")


class Fatal(Exception):
    pass


class Stop(Exception):
    pass


def now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def git(*args, check=True):
    return subprocess.run(["git", *args], cwd=ROOT, check=check, capture_output=True, text=True, encoding="utf-8")


def query_for(phrase, kind):
    words = [re.sub(r'[!+"\[\]()]', "", w) for w in phrase.split() if not w.startswith("-")]
    words = [w for w in words if w]
    if kind == "q":
        return '"' + " ".join(words) + '"'
    if kind == "e":
        return '"' + " ".join("!" + w for w in words) + '"'
    return " ".join(words)


def to_int(v):
    digits = re.sub(r"\D", "", str(v))
    return int(digits) if digits else 0


def fetch(query, region):
    """Частотность запроса или None, если получить её не удалось."""
    params = {"user": os.environ["XMLRIVER_USER"], "key": os.environ["XMLRIVER_KEY"],
              "pagetype": "history", "query": query}
    if region:
        params["regions"] = region
    url = API + "?" + urllib.parse.urlencode(params, quote_via=urllib.parse.quote)
    delay = 3
    last = None
    for _ in range(6):
        try:
            with urllib.request.urlopen(url, timeout=180) as resp:
                data = json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as e:
            body = e.read().decode("utf-8", "replace")
            try:
                data = json.loads(body)
            except ValueError:
                data = {"code": 500 if e.code >= 500 or e.code == 429 else e.code, "error": body[:200]}
        except Exception as e:  # сеть, таймаут, битый JSON
            data = {"code": 500, "error": str(e)}

        if "totalValue" in data:
            return to_int(data["totalValue"])
        if data.get("noData") is True or data.get("code") == 15:
            return 0
        code = data.get("code")
        last = f"{code}: {data.get('error')}"
        if code in SKIP_CODES:
            print(f"  пропуск «{query}» — {last}")
            return None
        if code in RETRY_CODES or code is None:
            time.sleep(delay)
            delay = min(delay * 2, 60)
            continue
        raise Fatal(f"XMLRiver, ошибка {last}")
    print(f"  не удалось получить «{query}» — {last}")
    return None


def apply(db, results, region, day):
    items = db["keywords"] + [i for l in db.get("lists", []) for i in l["items"]]
    for item in items:
        res = results.get(norm(item["p"])[1])
        if not res:
            continue
        old = item.get("w") or {}
        w = dict(old) if old.get("r", "") == region else {}
        w.update(res)
        w["r"] = region
        w["d"] = day
        item["w"] = {k: w[k] for k in ("b", "q", "e", "r", "d") if k in w}


def publish(job_id, results, region, job_update, message):
    """Записывает результаты поверх свежей версии репозитория. Возвращает True, если задание отменили."""
    for attempt in range(6):
        git("fetch", "--depth=1", "origin", BRANCH)
        git("reset", "--hard", f"origin/{BRANCH}")
        job = load(JOB_PATH)
        if job.get("id") != job_id:
            raise Stop("задание заменено новым")
        cancelled = job.get("status") == "cancel"
        if results:
            db = load(DB_PATH)
            apply(db, results, region, date.today().isoformat())
            DB_PATH.write_text(dump(db), encoding="utf-8")
        job.update(job_update)
        if cancelled:
            job.update({"status": "cancelled", "finished": now()})
        JOB_PATH.write_text(json.dumps(job, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
        git("add", str(DB_PATH), str(JOB_PATH))
        if git("diff", "--cached", "--quiet", check=False).returncode == 0:
            return cancelled
        git("commit", "-q", "-m", message)
        if git("push", "-q", "origin", f"HEAD:{BRANCH}", check=False).returncode == 0:
            return cancelled
        time.sleep(2 + attempt * 3)
    raise RuntimeError("не удалось отправить результаты в репозиторий")


def mark_failed():
    if not JOB_PATH.exists():
        return
    job = load(JOB_PATH)
    if job.get("status") in ("queued", "running", "cancel"):
        publish(job["id"], {}, job.get("region", ""),
                {"status": "error", "error": "сбор прервался, подробности в логе GitHub Actions", "finished": now()},
                "Wordstat: сбор прервался")


def main():
    if "--fail" in sys.argv:
        return mark_failed()

    job = load(JOB_PATH)
    if job.get("status") != "queued":
        print(f"Нет задания в очереди (статус: {job.get('status')})")
        return
    job_id = job["id"]
    region = str(job.get("region") or "")
    kinds = [k for k in job.get("types", ["b"]) if k in ("b", "q", "e")] or ["b"]
    phrases = list(dict.fromkeys(job["phrases"]))
    total = len(phrases)
    print(f"Задание {job_id}: {total} фраз, типы {kinds}, регион «{region or 'все'}», потоков {THREADS}")

    if publish(job_id, {}, region, {"status": "running", "started": now(), "heartbeat": now(), "done": 0,
                                     "total": total, "failed": 0}, "Wordstat: старт сбора"):
        return

    results, done, failed = {}, 0, 0
    pool = ThreadPoolExecutor(THREADS)
    try:
        for start in range(0, total, BATCH):
            chunk = phrases[start:start + BATCH]
            tasks = [(p, k) for p in chunk for k in kinds]
            values = list(pool.map(lambda t: fetch(query_for(*t), region), tasks))
            for (phrase, kind), value in zip(tasks, values):
                if value is None:
                    failed += 1
                else:
                    results.setdefault(norm(phrase)[1], {})[kind] = value
            done += len(chunk)
            print(f"{done}/{total}")
            last = done >= total
            update = {"done": done, "failed": failed, "heartbeat": now()}
            if last:
                update.update({"status": "done", "finished": now()})
            if publish(job_id, results, region, update,
                       f"Wordstat: частотность {done}/{total}" + (" — готово" if last else "")):
                print("Задание отменено")
                return
    except Fatal as e:
        pool.shutdown(wait=False, cancel_futures=True)
        print(e)
        publish(job_id, results, region,
                {"status": "error", "error": str(e), "done": done, "failed": failed, "finished": now()},
                "Wordstat: сбор остановлен из-за ошибки")
        sys.exit(1)
    except Stop as e:
        print(e)
    finally:
        pool.shutdown(wait=False, cancel_futures=True)


if __name__ == "__main__":
    main()
