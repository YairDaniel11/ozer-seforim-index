#!/usr/bin/env python3
"""חבילות ספרים (טקסט ואינדקס) מהמאגר Otzarya-Unofficial-Books, לכל תיקייה עליונה.
התוכן נכתב ב-build_pack של ozer-seforim-index (פורמט 2), ועליו נוספות שתי טבלאות:
  folder(id, parent, title, ord)          עץ התיקיות של המאגר
  place(bookId, folder, ord, versionOf)   התיקייה של כל ספר; versionOf = הספר הראשי, אם זו מהדורה נוספת שלו
מספרי הספרים נגזרים מהשם, ולא מהמספר במאגר: הם לא מתנגשים בספרים של אוצריא, ונשארים קבועים בין מהדורות (סימניות).

תיקייה גדולה מתחלקת לכמה חבילות (LIMIT), לפי תת התיקיות: כך אפשר להוריד רק חלק, וכל קובץ נשאר מתחת ל-100MB.

ספרים שב-held.tsv (ליד הקובץ הזה) לא נכנסים. קטעים שב-cuts.tsv מוסרים מתוך הספר (במסד עצמו, לפני הבנייה).

שימוש: build_packs.py ../build_index.py otzarya-unofficial-books-NN.db out/ [שם חבילה ...]   (בלי שמות: רק הרשימה)
"""
import collections, importlib.util, os, re, sqlite3, sys

spec = importlib.util.spec_from_file_location("build_index", sys.argv[1])
bi = importlib.util.module_from_spec(spec)
spec.loader.exec_module(bi)


def cut(path):
    """cuts.tsv: ספר, הכותרת שממנה מסירים, הכותרת הראשונה שנשארת, מילים שחייבות להופיע בקטע. רץ פעם אחת על כל קובץ."""
    db = sqlite3.connect(path)
    if db.execute("SELECT 1 FROM sqlite_master WHERE name = 'cuts_done'").fetchone():
        return db.close()
    src = bi.Source(path)
    plain = lambda c: re.sub("<[^>]*>", "", src.text(c) or "").strip()
    with open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "cuts.tsv"), encoding="utf-8") as f:
        rows = [l.rstrip("\n").split("\t") for l in f if l.strip() and l[0] != "#"]
    for book, start, end, must in rows:
        (bid,), = db.execute("SELECT id FROM book WHERE title = ?", (book,)).fetchall()
        lines = [(n, i, plain(c)) for n, i, c in db.execute(
            "SELECT l.lineIndex, l.id, c.content FROM line l JOIN line_content c ON c.id = l.id WHERE l.bookId = ? ORDER BY 1", (bid,))]
        heads = {r[0] for r in db.execute("SELECT lineId FROM tocEntry WHERE bookId = ?", (bid,))}
        (a,), = [[k] for k, l in enumerate(lines) if l[2] == start and l[1] in heads and must in lines[k + 1][2]]
        z = next(k for k in range(a + 1, len(lines)) if lines[k][2] == end and lines[k][1] in heads)
        gone = lines[a:z]
        ids = [(l[1],) for l in gone]
        db.executemany("DELETE FROM tocEntry WHERE lineId = ?", ids)
        db.executemany("DELETE FROM line_content WHERE id = ?", ids)
        db.executemany("DELETE FROM line WHERE id = ?", ids)
        db.executemany("UPDATE line SET lineIndex = ? WHERE id = ?", [(l[0] - len(gone), l[1]) for l in lines[z:]])
        print("הוסר מתוך %s: %d שורות" % (book, len(gone)), file=sys.stderr)
    db.execute("CREATE TABLE cuts_done(x)")
    db.commit()
    db.close()


cut(sys.argv[2])
src = bi.Source(sys.argv[2])
out, want = sys.argv[3], sys.argv[4:]
os.makedirs(out, exist_ok=True)
NAMES = {"תנ״ך": "tanach", "משנה": "mishna", "תוספתא": "tosefta", "תלמוד בבלי": "bavli", "תלמוד ירושלמי": "yerushalmi",
         "מדרש": "midrash", "הלכה": "halacha", "שו״ת": "shut", "קבלה": "kabbala", "סדר התפילה": "tefila",
         "מחשבת ישראל": "machshava", "חסידות": "chasidut", "ספרי מוסר": "musar", "בית שני": "bayit-sheni", "ספרות עזר": "ezer"}
cat = {i: (p or 0, t, o) for i, p, t, o in src.db.execute("SELECT id, parentId, title, orderIndex FROM category")}
books = {i: (c, t, o) for i, c, t, o in src.db.execute("SELECT id, categoryId, title, orderIndex FROM book")}
with open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "held.tsv"), encoding="utf-8") as f:
    held = {l.split("\t")[0].strip() for l in f if l.strip() and l[0] != "#"}
missing = held - {b[1] for b in books.values()}
assert not missing, "ברשימת held.tsv ולא במאגר (אולי השם השתנה): %s" % missing
books = {i: b for i, b in books.items() if b[1] not in held}
version = {i: (p, v) for i, p, v in src.db.execute("SELECT versionBookId, primaryTitle, versionTitle FROM book_version_link ORDER BY priority DESC")}


def new_id(b):
    return 1000000000 + bi.fnv(books[b][1]) % 1000000000000


assert len({new_id(b) for b in books}) == len(books), "שני ספרים קיבלו אותו מספר"


def name(b):
    t = books[b][1]
    if b in version and bi.norm(version[b][0]) == bi.norm(t):  # "רש״י על הושע" גם כאן וגם באוצריא
        return "%s (%s)" % (t, version[b][1] or "מהדורה אחרת")
    return t


LIMIT = 58 << 20  # של הטקסט הדחוס במאגר; החבילה יוצאת גדולה ממנו בערך פי 1.5
size = dict(src.db.execute("SELECT l.bookId, sum(length(c.content)) FROM line l JOIN line_content c ON c.id = l.id GROUP BY 1"))


def path(c):
    out = []
    while c in cat:
        out.insert(0, c)
        c = cat[c][0]
    return out


def split(ids):
    """רשימה של (שם, ספרים). ids לפי סדר התיקיות."""
    total = lambda l: sum(size.get(b, 0) for b in l)
    if total(ids) <= LIMIT:
        return [(None, ids)]
    subs = collections.OrderedDict()
    for b in ids:
        p = path(books[b][0])
        subs.setdefault(p[1] if len(p) > 1 else 0, []).append(b)
    out, cur, names = [], [], []

    def close():
        if cur:
            out.append((", ".join(names[:3]) + (" ועוד" if len(names) > 3 else ""), list(cur)))
        del cur[:], names[:]

    for c, l in subs.items():
        name = cat[c][1] if c else "שונות"
        if total(l) > LIMIT:  # תת תיקייה אחת גדולה מדי: לפי התיקיות שבתוכה (מחבר), ברצף
            close()
            parts, groups = [[]], collections.OrderedDict()
            for b in l:
                p = path(books[b][0])
                groups.setdefault(p[2] if len(p) > 2 else -b, []).append(b)
            want_n = -(-total(l) // LIMIT)
            for g in groups.values():
                pieces = [g] if total(g) <= LIMIT else [[b] for b in g]
                for x in pieces:
                    if parts[-1] and total(parts[-1]) + total(x) > max(LIMIT * 0.9, total(l) / want_n):
                        parts.append([])
                    parts[-1] += x
            for i, x in enumerate(parts):
                out.append(("%s %d מתוך %d" % (name, i + 1, len(parts)), x))
            continue
        if total(cur) + total(l) > LIMIT:
            close()
        cur += l
        names.append(name)
    close()
    return out


tops = collections.defaultdict(list)
for b in sorted(books, key=lambda x: books[x][2]):
    tops[bi.top_of(cat, books[b][0])].append(b)
for top, all_ids in sorted(tops.items(), key=lambda x: len(x[1])):
  parts = split(all_ids)
  for i, (part, ids) in enumerate(parts):
    file = "seforim-pack-u-%s%s.db" % (NAMES.get(cat[top][1], "c%d" % top), "" if part is None else "-%d" % (i + 1))
    title = cat[top][1] + " - ספרים נוספים" + (": " + part if part else "")
    if file not in want:
        if not want:
            print("%s\t%s\t%d ספרים\t%dMB" % (file, title, len(ids), sum(size.get(b, 0) for b in ids) >> 20))
        continue
    path_ = os.path.join(out, file)
    print("בונה %s: %d ספרים" % (title, len(ids)), flush=True)
    bi.build_pack(src, ids, path_ + ".new", -1, title)
    db = sqlite3.connect(path_ + ".new")
    db.create_function("nid", 1, new_id)
    db.execute("CREATE TABLE folder(id INTEGER PRIMARY KEY, parent INTEGER, title TEXT, ord INTEGER)")
    db.execute("CREATE TABLE place(bookId INTEGER PRIMARY KEY, folder INTEGER, ord INTEGER, versionOf TEXT)")
    used = set()
    for b in ids:
        c = books[b][0]
        db.execute("INSERT INTO place VALUES(?, ?, ?, ?)", (new_id(b), c, books[b][2], version[b][0] if b in version else None))
        db.execute("UPDATE book SET title = ? WHERE id = ?", (name(b), b))
        while c and c not in used:
            used.add(c)
            db.execute("INSERT INTO folder VALUES(?, ?, ?, ?)", (c,) + cat[c])
            c = cat[c][0]
    db.execute("UPDATE toc SET bookId = nid(bookId)")
    db.execute("UPDATE book SET id = nid(id)")
    db.execute("INSERT INTO meta VALUES('source', 'Otzarya-Unofficial-Books')")
    db.commit()
    db.execute("VACUUM")
    db.close()
    os.replace(path_ + ".new", path_)
    print("  %s: %.1f MB" % (os.path.basename(path_), os.path.getsize(path_) / 1048576.0), flush=True)
