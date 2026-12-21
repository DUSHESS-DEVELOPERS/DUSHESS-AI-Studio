"""Транзакции, дерево версий и полнотекстовый индекс."""

import json
import re
import sqlite3
import time
from contextlib import closing, contextmanager

from backend.config import DATA, MINI_NAME, Settings, defaults, tr

DB = DATA / "dushess.sqlite3"


@contextmanager
def connection():
    with closing(sqlite3.connect(DB, timeout=8)) as db:
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA foreign_keys=ON")
        with db:
            yield db


def init():
    with connection() as db:
        db.execute("PRAGMA journal_mode=WAL")
        db.executescript("""
  CREATE TABLE IF NOT EXISTS meta(key TEXT PRIMARY KEY,value TEXT NOT NULL);
  CREATE TABLE IF NOT EXISTS chats(id INTEGER PRIMARY KEY AUTOINCREMENT,title TEXT,leaf INTEGER,updated REAL);
  CREATE TABLE IF NOT EXISTS nodes(
    id INTEGER PRIMARY KEY AUTOINCREMENT,chat INTEGER REFERENCES chats ON DELETE CASCADE,
    parent INTEGER REFERENCES nodes ON DELETE CASCADE,question TEXT,answer TEXT DEFAULT '',
    model TEXT,status TEXT,request_id TEXT UNIQUE,created REAL,events TEXT DEFAULT '[]',
    vote INTEGER DEFAULT 0,correction TEXT DEFAULT '',files TEXT DEFAULT '[]');
  CREATE INDEX IF NOT EXISTS by_chat ON nodes(chat,parent);
  CREATE INDEX IF NOT EXISTS by_parent ON nodes(parent);
  CREATE TABLE IF NOT EXISTS facts(key TEXT PRIMARY KEY,value TEXT,ref INTEGER REFERENCES nodes ON DELETE CASCADE);
  CREATE TABLE IF NOT EXISTS files(id TEXT PRIMARY KEY,name TEXT,mime TEXT,body TEXT,kb INTEGER);
  CREATE TABLE IF NOT EXISTS chunks(file TEXT REFERENCES files ON DELETE CASCADE,part INTEGER,body TEXT,vector BLOB);
  CREATE VIRTUAL TABLE IF NOT EXISTS search USING fts5(question, answer, tokenize='unicode61');
  CREATE TRIGGER IF NOT EXISTS added AFTER INSERT ON nodes BEGIN
   INSERT INTO search(rowid,question,answer) VALUES(new.id,new.question,new.answer); END;
  CREATE TRIGGER IF NOT EXISTS changed AFTER UPDATE OF answer ON nodes BEGIN
   UPDATE search SET answer=new.answer WHERE rowid=new.id; END;
  CREATE TRIGGER IF NOT EXISTS dropped AFTER DELETE ON nodes BEGIN
   DELETE FROM search WHERE rowid=old.id; END;
  """)
        db.execute("UPDATE nodes SET status='interrupted' WHERE status='running'")
        old = DATA / "backups" / "chat_memory.sqlite3"
        if (
            old.exists()
            and not db.execute("SELECT 1 FROM meta WHERE key='migrated'").fetchone()
        ):
            with closing(sqlite3.connect(old.as_uri() + "?mode=ro", uri=True)) as src:
                src.row_factory = sqlite3.Row
                cfg = defaults()
                cfg.memory = bool(
                    dict(src.execute("SELECT name,value FROM preferences")).get(
                        "memory", 1
                    )
                )
                db.execute(
                    "INSERT OR IGNORE INTO meta VALUES('settings',?)",
                    (cfg.model_dump_json(),),
                )
                for (c,) in src.execute("SELECT id FROM chats"):
                    rows = src.execute(
                        "SELECT m.*,l.answer target FROM messages m LEFT JOIN chat_lessons l ON m.id=l.message_id WHERE m.chat=? ORDER BY m.id",
                        (c,),
                    ).fetchall()
                    if not rows:
                        continue
                    chat = db.execute(
                        "INSERT INTO chats(title,updated) VALUES(?,?)",
                        (rows[0]["question"][:80], time.time()),
                    ).lastrowid
                    leaf = None
                    for r in rows:
                        leaf = db.execute(
                            "INSERT INTO nodes(chat,parent,question,answer,model,status,created,correction,vote) VALUES(?,?,?,?,'mini','done',?,?,?)",
                            (
                                chat,
                                leaf,
                                r["question"],
                                r["answer"],
                                time.time(),
                                r["target"] or "",
                                int(bool(r["target"])),
                            ),
                        ).lastrowid
                        if r["fact_key"]:
                            db.execute(
                                "INSERT OR REPLACE INTO facts VALUES(?,?,?)",
                                (r["fact_key"], r["fact_value"], leaf),
                            )
                    db.execute("UPDATE chats SET leaf=? WHERE id=?", (leaf, chat))
            db.execute("INSERT INTO meta VALUES('migrated','1')")


def get(key, default=None):
    with connection() as db:
        row = db.execute("SELECT value FROM meta WHERE key=?", (key,)).fetchone()
        return json.loads(row[0]) if row else default


def put(key, value):
    with connection() as db:
        db.execute(
            "INSERT OR REPLACE INTO meta VALUES(?,?)",
            (key, json.dumps(value, ensure_ascii=False)),
        )


def settings() -> Settings:
    cfg = Settings.model_validate(get("settings") or defaults().model_dump())
    if not any(p.id == "local" for p in cfg.providers):
        cfg.providers.insert(0, defaults().providers[0])
    # В старых настройках подписи встроенной модели сохранены вместе с параметрами.
    for p in cfg.providers:
        if p.id == "mini" and p.kind == "mini":
            p.name = p.model = MINI_NAME
    return cfg


def chats(q=""):
    with connection() as db:
        words = re.findall(r"\w+", q[:150])
        if words:
            query = " AND ".join('"' + w + '"*' for w in words)
            return [
                dict(r)
                for r in db.execute(
                    """SELECT c.*,max(n.id) AS hit FROM search JOIN nodes n ON n.id=search.rowid JOIN chats c ON c.id=n.chat WHERE search MATCH ? GROUP BY c.id ORDER BY updated DESC""",
                    (query,),
                )
            ]
        return [
            dict(r) for r in db.execute("SELECT * FROM chats ORDER BY updated DESC")
        ]


def tree(chat):
    with connection() as db:
        return [
            dict(dict(r), events=json.loads(r["events"]), files=json.loads(r["files"]))
            for r in db.execute("SELECT * FROM nodes WHERE chat=? ORDER BY id", (chat,))
        ]


def begin(req):
    with connection() as db:
        db.execute("BEGIN IMMEDIATE")
        if db.execute(
            "SELECT 1 FROM nodes WHERE request_id=?", (req.request_id,)
        ).fetchone():
            raise ValueError("duplicate")
        chat = (
            req.chat
            or db.execute(
                "INSERT INTO chats(title) VALUES(?)", (req.question[:80],)
            ).lastrowid
        )
        if (
            req.parent is not None
            and not db.execute(
                "SELECT 1 FROM nodes WHERE id=? AND chat=?", (req.parent, chat)
            ).fetchone()
        ):
            raise ValueError("parent")
        nid = db.execute(
            """INSERT INTO nodes(chat,parent,question,model,status,request_id,created,files) VALUES(?,?,?,?,'running',?,?,?)""",
            (
                chat,
                req.parent,
                req.question,
                req.provider,
                req.request_id,
                time.time(),
                json.dumps(req.files),
            ),
        ).lastrowid
        db.execute(
            "UPDATE chats SET leaf=?,updated=? WHERE id=?", (nid, time.time(), chat)
        )
        return chat, nid


def save(nid, answer, status, events):
    with connection() as db:
        db.execute(
            "UPDATE nodes SET answer=?,status=?,events=? WHERE id=?",
            (answer, status, json.dumps(events), nid),
        )


def path(chat, parent):
    nodes = {n["id"]: n for n in tree(chat)}
    result = []
    while parent:
        node = nodes[parent]
        if node["status"] == "done":
            result.append(node)
        parent = node["parent"]
    return result[::-1]


def lessons():
    with connection() as db:
        return [
            dict(r)
            for r in db.execute(
                """SELECT question,coalesce(nullif(correction,''),answer) answer FROM nodes WHERE vote=1 AND status='done' ORDER BY id DESC"""
            )
        ]


def restore(rows):
    if not isinstance(rows, list) or not 1 <= len(rows) <= 10000:
        raise ValueError(
            tr("Нужен список из 1–10 000 сообщений.", "Expected 1–10,000 messages.")
        )
    with connection() as db:
        ids: dict[int | str | None, int | None] = {None: None}
        chat = None
        previous = None
        for i, r in enumerate(rows, 1):
            invalid = tr(
                f"Проверьте сообщение №{i} в файле.", f"Check message {i} in the file."
            )
            if not isinstance(r, dict):
                raise ValueError(invalid)
            key = r.get("id", i)
            parent = r.get("parent", previous)
            status = r.get("status", "done")
            if (
                type(key) not in (int, str)
                or (parent is not None and type(parent) not in (int, str))
                or parent not in ids
                or key in ids
                or not all(isinstance(r.get(k), str) for k in ("question", "answer"))
                or status not in ("done", "running", "interrupted", "failed")
            ):
                raise ValueError(invalid)
            if chat is None:
                chat = db.execute(
                    "INSERT INTO chats(title,updated) VALUES(?,?)",
                    (r["question"][:80], time.time()),
                ).lastrowid
            # Поток из экспортированного диалога нельзя продолжить после импорта.
            if status == "running":
                status = "interrupted"
            events = []
            if status != "done":
                notice = (
                    tr("Ответ завершился с ошибкой.", "The response failed.")
                    if status == "failed"
                    else tr("Ответ был прерван.", "The response was interrupted.")
                )
                events.append({"type": "error", "text": notice})
            ids[key] = db.execute(
                "INSERT INTO nodes(chat,parent,question,answer,model,status,events,created) VALUES(?,?,?,?,?,?,?,?)",
                (
                    chat,
                    ids[parent],
                    r["question"],
                    r["answer"],
                    str(r.get("model", "import")),
                    status,
                    json.dumps(events),
                    time.time(),
                ),
            ).lastrowid
            previous = key
        if chat is None or previous is None:
            raise ValueError("Missing chat")
        db.execute("UPDATE chats SET leaf=? WHERE id=?", (ids[previous], chat))
        return chat
