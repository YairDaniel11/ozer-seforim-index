#!/usr/bin/env python3
"""דוחס את החבילות וכותב index.json באותה צורה של הרשימה הראשית. שימוש: make_index.py out/ <קידומת הכתובות> <מהדורה>"""
import glob, json, os, sqlite3, sys, time
import zstandard

out, base, edition = sys.argv[1:4]
ORDER = ["tanach", "midrash", "mishna", "bavli", "yerushalmi", "tosefta", "halacha", "shut", "kabbala", "tefila",
         "machshava", "chasidut", "musar", "ezer", "bayit-sheni"]
held = {l.split("\t")[0].strip() for l in open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "held.tsv"), encoding="utf-8")
        if l.strip() and l[0] != "#"}


def key(path):
    n = os.path.basename(path)[len("seforim-pack-u-"):-3]
    for i, o in enumerate(ORDER):
        if n == o or (n.startswith(o + "-") and n[len(o) + 1:].isdigit()):
            return i, int(n[len(o) + 1:] or 0)
    return len(ORDER), 0


files, books = [], 0
for p in sorted(glob.glob(os.path.join(out, "seforim-pack-u-*.db")), key=key):
    db = sqlite3.connect(p)
    m = dict(db.execute("SELECT key, value FROM meta"))
    titles = {t for t, in db.execute("SELECT title FROM book")}
    assert not titles & held, titles & held
    assert db.execute("PRAGMA integrity_check").fetchone()[0] == "ok", p
    db.close()
    books += len(titles)
    size = os.path.getsize(p)
    with open(p, "rb") as i, open(p + ".zst", "wb") as o:
        params = zstandard.ZstdCompressionParameters.from_level(19, threads=-1)
        zstandard.ZstdCompressor(compression_params=params).copy_stream(i, o, size=size)
    os.remove(p)
    name = os.path.basename(p)
    files.append({"type": "pack", "format": 2, "name": name, "title": m["title"], "size": os.path.getsize(p + ".zst"), "db_size": size,
                  "zst": True, "max_line_id": -1, "lines": int(m["lines"]), "books": int(m["books"]), "base": False,
                  "url": base + name + ".zst"})
json.dump({"format": 1, "source": "Otzarya-Unofficial-Books", "edition": int(edition), "built": time.strftime("%Y-%m-%d"), "files": files},
          open(os.path.join(out, "index.json"), "w", encoding="utf-8"), ensure_ascii=False, indent=1)
gb = lambda k: sum(f[k] for f in files) / 1073741824
print("חבילות ספרים עם אינדקס חיפוש מהמאגר [Otzarya-Unofficial-Books](https://github.com/YairDaniel11/Otzarya-Unofficial-Books), מהדורה %s.\n" % edition)
print("הקבצים מיועדים לשימוש פרטי בלבד, ואינם חלק מההפצה הרשמית של אוצריא. אסור להשתמש בהם שימוש מסחרי.\n")
print("%d ספרים ב-%d קבצים: %.2fGB להורדה, %.2fGB בטלפון.\n" % (books, len(files), gb("size"), gb("db_size")))
print("| מה יש בקובץ | ספרים | הורדה |\n|---|---|---|")
for f in files:
    print("| [%s](%s) | %d | %.1fMB |" % (f["title"], f["url"], f["books"], f["size"] / 1048576))
