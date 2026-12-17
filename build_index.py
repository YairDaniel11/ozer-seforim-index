#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
בניית אינדקס חיפוש בתוכן למאגר הספרים של אוצריא / זית (seforim.db), בשביל "עוזר אישי".

האינדקס הוא קובץ SQLite קטן עם טבלת FTS4 בלי תוכן (content=""): לכל שורה במאגר נשמרות רק
המילים המנורמלות, וה-docid הוא line.id. הטקסט עצמו נקרא מהמאגר שבמכשיר, כך שהאינדקס תקף
רק לאותה מהדורה של המאגר (נבדק לפי max_line_id בטבלת meta).

שימוש:
  python3 build_index.py seforim.db -o out/                 # קובץ אחד לכל המאגר
  python3 build_index.py seforim.db -o out/ --split-top     # קובץ לכל קטגוריה עליונה (תנ"ך, משנה...)
  python3 build_index.py seforim.db -o out/ --category תנך  # רק קטגוריה אחת (כולל תתי-קטגוריות)
  --url-base https://github.com/OWNER/REPO/releases/download/TAG/   # לכתובות ב-index.json

דרישות: Python 3.8+. למאגרים דחוסים (אוצריא סכמה 6+, line_content + zstd_dict): pip install zstandard
"""
import argparse, json, os, re, sqlite3, sys, time

# ---------- נרמול: חייב להיות זהה ל-SeforimRef.norm ב-Java ----------

_BR = re.compile(r'(?i)<br\s*/?>')
_TAG = re.compile(r'<[^>]*>')
_WS = re.compile(r'\s+')
_QUOTES = set('"\'\u05F3\u05F4\u2019\u201D\u201C')


def clean(s):
    if s is None:
        return ""
    s = _BR.sub(" ", s)
    s = _TAG.sub(" ", s)
    # אותו סדר החלפות כמו ב-Java (לא html.unescape - כדי להישאר זהים)
    s = (s.replace("&nbsp;", " ").replace("&quot;", '"').replace("&lt;", "<").replace("&gt;", ">")
         .replace("&#39;", "'").replace("&amp;", "&"))
    return _WS.sub(" ", s).strip()


# טבלת תרגום אחת (מהיר בהרבה מלולאה בפייתון): מחיקת ניקוד/טעמים וגרשיים, A-Z -> a-z
_TRANS = {o: None for o in range(0x0591, 0x05C8) if o != 0x05BE}
_TRANS.update({ord(c): None for c in _QUOTES})
_TRANS.update({o: o + 32 for o in range(ord('A'), ord('Z') + 1)})
_NOT_WORD = re.compile(r'[^\u05D0-\u05EA0-9a-z]+')


def norm(s):
    s = clean(s).translate(_TRANS)
    return _NOT_WORD.sub(" ", s).strip()


# ---------- קריאת המאגר ----------

class Source:
    def __init__(self, path):
        self.db = sqlite3.connect("file:%s?mode=ro" % os.path.abspath(path), uri=True)
        self.db.text_factory = lambda b: b.decode("utf-8", "replace")
        tables = {r[0] for r in self.db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        for t in ("book", "line"):
            if t not in tables:
                sys.exit("זה לא מאגר ספרים של אוצריא/זית: חסרה הטבלה %s" % t)
        self.split = "line_content" in tables
        self.dicts = {}
        self.any_dict = None
        if "zstd_dict" in tables:
            try:
                import zstandard
            except ImportError:
                sys.exit("המאגר דחוס ב-zstd. צריך להתקין: pip install zstandard")
            self.zstd = zstandard
            for (blob,) in self.db.execute("SELECT dict FROM zstd_dict"):
                if blob is None or len(blob) < 8:
                    continue
                d = zstandard.ZstdCompressionDict(bytes(blob))
                did = int.from_bytes(bytes(blob[4:8]), "little")
                self.dicts[did] = zstandard.ZstdDecompressor(dict_data=d)
                self.any_dict = self.any_dict or self.dicts[did]
        self.plain = None

    def text(self, v):
        if v is None:
            return ""
        if isinstance(v, str):
            return v
        b = bytes(v)
        if len(b) >= 4 and b[:4] == b"\x28\xb5\x2f\xfd":
            dec = self._dec_for(b)
            try:
                return dec.decompress(b).decode("utf-8", "replace")
            except Exception:
                try:  # בלי גודל ב-header של ה-frame
                    return dec.decompressobj().decompress(b).decode("utf-8", "replace")
                except Exception:
                    return ""
        return b.decode("utf-8", "replace")

    def _dec_for(self, f):
        if self.plain is None:
            import zstandard
            self.plain = zstandard.ZstdDecompressor()
        fhd = f[4]
        flag = fhd & 3
        single = (fhd & 0x20) != 0
        pos = 5 + (0 if single else 1)
        size = [0, 1, 2, 4][flag]
        if size == 0:
            return self.any_dict or self.plain
        did = int.from_bytes(f[pos:pos + size], "little")
        return self.dicts.get(did) or self.any_dict or self.plain

    def max_line_id(self):
        return self.db.execute("SELECT max(id) FROM line").fetchone()[0] or 0

    def categories(self):
        """id -> (parentId, title)"""
        cols = [r[1] for r in self.db.execute("PRAGMA table_info(category)")]
        if not cols:
            return {}
        parent = "parentId" if "parentId" in cols else None
        rows = self.db.execute("SELECT id, %s, title FROM category" % (parent or "NULL"))
        return {r[0]: (r[1], r[2] or "") for r in rows}

    def books(self):
        return list(self.db.execute("SELECT id, categoryId, title FROM book ORDER BY id"))

    def base_books(self):
        """ספרי יסוד (book.isBaseBook), או None אם אין עמודה כזאת."""
        cols = [r[1] for r in self.db.execute("PRAGMA table_info(book)")]
        if "isBaseBook" not in cols:
            return None
        return {r[0] for r in self.db.execute("SELECT id FROM book WHERE isBaseBook")}

    def lines(self, book_ids):
        q = ("SELECT l.id, lc.content FROM line l LEFT JOIN line_content lc ON lc.id = l.id WHERE l.bookId = ? ORDER BY l.lineIndex"
             if self.split else "SELECT id, content FROM line WHERE bookId = ? ORDER BY lineIndex")
        for bid in book_ids:
            for lid, content in self.db.execute(q, (bid,)):
                yield lid, self.text(content)


def top_of(cats, cid):
    seen = set()
    while cid in cats and cats[cid][0] not in (None, 0) and cid not in seen:
        seen.add(cid)
        cid = cats[cid][0]
    return cid


def under(cats, cid, target):
    seen = set()
    while cid is not None and cid not in seen:
        if cid == target:
            return True
        seen.add(cid)
        cid = cats.get(cid, (None,))[0]
    return False


def slug(n):
    # שמות קבצים באנגלית/מספרים בלבד: GitHub משנה שמות עם עברית, והאפליקציה מקבלת רק [A-Za-z0-9_.-]
    return str(n if n is not None else 0)


# ---------- כתיבת אינדקס ----------

def build(src, book_ids, out_path, max_id, title):
    if os.path.exists(out_path):
        os.remove(out_path)
    tmp = out_path + ".part"
    if os.path.exists(tmp):
        os.remove(tmp)
    db = sqlite3.connect(tmp)
    # תאימות לאנדרואיד 4.4 (SQLite 3.7.11): בלי WAL, FTS4 רגיל, גודל עמוד ברירת מחדל
    db.execute("PRAGMA journal_mode=DELETE")
    db.execute("PRAGMA page_size=4096")
    db.execute('CREATE VIRTUAL TABLE fts USING fts4(content="", text)')
    db.execute("CREATE TABLE meta(key TEXT PRIMARY KEY, value TEXT)")
    n = 0
    batch = []
    t0 = time.time()
    for lid, text in src.lines(book_ids):
        t = norm(text)
        if not t:
            continue
        batch.append((lid, t))
        if len(batch) >= 5000:
            db.executemany("INSERT INTO fts(docid, text) VALUES(?, ?)", batch)
            n += len(batch)
            batch = []
            if n % 200000 == 0:
                print("  %s: %d שורות (%.0f שניות)" % (title, n, time.time() - t0), flush=True)
    if batch:
        db.executemany("INSERT INTO fts(docid, text) VALUES(?, ?)", batch)
        n += len(batch)
    db.execute("INSERT INTO fts(fts) VALUES('optimize')")
    meta = {"max_line_id": str(max_id), "built": time.strftime("%Y-%m-%d"), "title": title,
            "lines": str(n), "books": str(len(book_ids)), "format": "1"}
    db.executemany("INSERT INTO meta VALUES(?, ?)", list(meta.items()))
    db.commit()
    db.execute("VACUUM")
    db.close()
    os.rename(tmp, out_path)
    return n


def main():
    ap = argparse.ArgumentParser(description="בניית אינדקס חיפוש לעוזר אישי מתוך seforim.db")
    ap.add_argument("db")
    ap.add_argument("-o", "--out", default=".")
    ap.add_argument("--split-top", action="store_true", help="קובץ נפרד לכל קטגוריה עליונה")
    ap.add_argument("--category", help="רק הקטגוריה הזאת (שם, כמו שמופיע באוצריא)")
    ap.add_argument("--max-size", type=int, default=1900 * 1024 * 1024,
                    help="עם --split-top: קובץ גדול מזה מפוצל לתתי-קטגוריות (בייטים)")
    ap.add_argument("--split-base", action="store_true",
                    help="קובץ נפרד לספרי היסוד (book.isBaseBook) ולשאר הספרים בכל קטגוריה")
    ap.add_argument("--gzip", action="store_true", help="לדחוס כל קובץ ל-.db.gz להורדה (האפליקציה פותחת בזמן ההורדה)")
    ap.add_argument("--zstd", action="store_true",
                    help="לדחוס כל קובץ ל-.db.zst (רמה 19, קטן מ-gzip בכ-10%%; האפליקציה פותחת בזמן ההורדה)")
    ap.add_argument("--url-base", default="", help="קידומת לכתובות ב-index.json")
    a = ap.parse_args()

    src = Source(a.db)
    os.makedirs(a.out, exist_ok=True)
    max_id = src.max_line_id()
    cats = src.categories()
    books = src.books()
    base = src.base_books() if a.split_base else None
    if a.split_base:
        if not base:
            print("אין סימון ספרי יסוד במאגר (isBaseBook) - בלי הפרדה.")
            base = None
        else:
            print("ספרי יסוד: %d מתוך %d" % (len(base), len(books)))

    def only(ids, kind):
        if kind == "base":
            return [b for b in ids if b in base]
        if kind == "more":
            return [b for b in ids if b not in base]
        return ids

    KIND_NAME = {"base": ("-b", " - ספרי יסוד"), "more": ("", " - מפרשים ושאר הספרים"), None: ("", "")}

    # ספרים לפי קטגוריה ישירה, וילדים של כל קטגוריה
    direct, children = {}, {}
    for b, cid, _ in books:
        direct.setdefault(cid, []).append(b)
    for c, (par, _) in cats.items():
        children.setdefault(par, []).append(c)

    def subtree(cid):
        out, stack, seen = [], [cid], set()
        while stack:
            x = stack.pop()
            if x in seen:
                continue
            seen.add(x)
            out.extend(direct.get(x, []))
            stack.extend(children.get(x, []))
        return out

    def ctitle(cid):
        return cats.get(cid, (None, "שונות"))[1] or "שונות"

    # כל פריט: (שם קובץ, כותרת, ספרים, קטגוריה שאפשר לפצל או None)
    work = []
    if a.category:
        want = norm(a.category)
        ids = [c for c, (_, t) in cats.items() if norm(t) == want]
        if not ids:
            sys.exit("לא מצאתי קטגוריה בשם " + a.category)
        work.append(("seforim-index-%s.db" % ("c" + slug(ids[0])), a.category, subtree(ids[0]), ids[0], None))
    elif a.split_top:
        tops = sorted({top_of(cats, cid) for _, cid, _ in books}, key=lambda x: (x is None, x or 0))
        for top in tops:
            ids = subtree(top) if top in cats else direct.get(top, [])
            kinds = ("base", "more") if base else (None,)
            for k in kinds:
                suf, tsuf = KIND_NAME[k]
                work.append(("seforim-index-%s%s.db" % (slug(top), suf), ctitle(top) + tsuf, only(ids, k),
                             top if top in cats else None, k))
    else:
        work.append(("seforim-index.db", "כל הספרים", [b for b, _, _ in books], None, None))

    files = []
    while work:
        name, title, ids, cid, kind = work.pop(0)
        if not ids:
            continue
        path = os.path.join(a.out, name)
        print("בונה %s - %s (%d ספרים)..." % (name, title, len(ids)), flush=True)
        n = build(src, ids, path, max_id, title)
        size = os.path.getsize(path)
        print("  %d שורות, %.1f MB" % (n, size / 1048576.0), flush=True)
        if size > a.max_size and cid is not None and children.get(cid) and a.split_top:
            # גדול מדי לקובץ אחד בשחרור: מפצלים לתתי-קטגוריות
            print("  גדול מ-%.1f GB, מפצל לתתי-קטגוריות" % (a.max_size / 1073741824.0), flush=True)
            os.remove(path)
            suf, tsuf = KIND_NAME[kind]
            if direct.get(cid):
                work.insert(0, ("seforim-index-%s-0%s.db" % (slug(cid), suf), title, only(direct[cid], kind), None, kind))
            for ch in sorted(children[cid]):
                work.insert(0, ("seforim-index-%s%s.db" % (slug(ch), suf), ctitle(cid) + " - " + ctitle(ch) + tsuf,
                                only(subtree(ch), kind), ch, kind))
            continue
        if size >= 2 * 1024 ** 3:
            print("  אזהרה: הקובץ גדול מ-2GB ולא יעלה לשחרור ב-GitHub.")
        entry = {"name": name, "title": title, "size": size, "db_size": size, "max_line_id": max_id, "lines": n,
                 "books": len(ids), "base": kind == "base"}
        fname = name
        if a.zstd:
            import zstandard
            fname = name + ".zst"
            params = zstandard.ZstdCompressionParameters.from_level(19, threads=-1)  # חלון 8MB: מתאים לטלפון ישן
            with open(path, "rb") as fi, open(os.path.join(a.out, fname), "wb") as fo:
                zstandard.ZstdCompressor(compression_params=params).copy_stream(fi, fo, size=size)
            os.remove(path)
            entry["size"] = os.path.getsize(os.path.join(a.out, fname))
            entry["zst"] = True
            print("  דחוס: %.1f MB" % (entry["size"] / 1048576.0), flush=True)
        elif a.gzip:
            import gzip, shutil
            fname = name + ".gz"
            with open(path, "rb") as fi, gzip.open(os.path.join(a.out, fname), "wb", compresslevel=6) as fo:
                shutil.copyfileobj(fi, fo, 1 << 20)
            os.remove(path)
            entry["size"] = os.path.getsize(os.path.join(a.out, fname))
            entry["gz"] = True
            print("  דחוס: %.1f MB" % (entry["size"] / 1048576.0), flush=True)
        entry["url"] = a.url_base + fname if a.url_base else fname
        files.append(entry)

    with open(os.path.join(a.out, "index.json"), "w", encoding="utf-8") as f:
        files.sort(key=lambda f: (not f.get("base"), f["name"]))
        json.dump({"format": 1, "built": time.strftime("%Y-%m-%d"), "files": files}, f, ensure_ascii=False, indent=1)
    print("נכתב index.json עם %d קבצים." % len(files))


if __name__ == "__main__":
    main()
