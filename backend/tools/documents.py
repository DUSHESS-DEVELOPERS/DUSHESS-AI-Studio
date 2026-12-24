"""Локальный векторный поиск без сетевой загрузки моделей."""

import base64
import hashlib
import re
import uuid
from io import BytesIO

import numpy as np

from backend.config import DATA
from backend.files import writing
from backend.store import connection

TEXT_LIMIT = 16_000_000
IMAGE_FORMATS = ("PNG", "JPEG", "WEBP")


def join_text(lines, limit=TEXT_LIMIT):
    parts = []
    size = 0
    for line in lines:
        size += len(line) + bool(parts)
        if size > limit:
            raise ValueError("text")
        parts.append(line)
    return "\n".join(parts)


def vector(text: str):
    v = np.zeros(2048, dtype=np.float32)
    for word in re.findall(r"\w{2,}", text.casefold().replace("ё", "е")):
        for token in [word, *(word[i : i + 3] for i in range(len(word) - 2))]:
            v[
                int.from_bytes(hashlib.blake2b(token.encode(), digest_size=2).digest())
                % len(v)
            ] += 2 if token == word else 0.5
    return v / (np.linalg.norm(v) or 1)


def upload(name, raw, kb=False):
    if not raw or len(raw) > 16 * 1024**2:
        raise ValueError("1 B – 16 MiB")
    ext = name.lower().split(".")[-1]
    mime = "text/plain"
    if ext in ("jpg", "jpeg", "webp", "png"):
        if kb:
            raise ValueError("image")
        from PIL import Image

        try:
            with Image.open(BytesIO(raw), formats=IMAGE_FORMATS) as im:
                if im.format not in IMAGE_FORMATS or im.width * im.height > 20_000_000:
                    raise ValueError("image")
                mime = Image.MIME[im.format]
                im.verify()
        except (OSError, SyntaxError, Image.DecompressionBombError) as exc:
            raise ValueError("image") from exc
        body = ""
    elif ext == "pdf":
        from pypdf import PdfReader

        body = join_text(
            p.extract_text() or "" for p in PdfReader(BytesIO(raw)).pages[:200]
        )
    elif ext == "docx":
        from zipfile import ZipFile

        from docx import Document

        with ZipFile(BytesIO(raw)) as z:
            if sum(i.file_size for i in z.infolist()) > 64000000:
                raise ValueError("DOCX")
        body = join_text(p.text for p in Document(BytesIO(raw)).paragraphs)
    else:
        body = raw.decode("utf-8-sig")
    if len(body) > TEXT_LIMIT or (kb and not body.strip()):
        raise ValueError("text")
    fid = uuid.uuid4().hex
    with connection() as db:
        db.execute("INSERT INTO files VALUES(?,?,?,?,?)", (fid, name, mime, body, kb))
        if kb:
            for i in range(0, len(body), 720):
                part = body[i : i + 850]
                db.execute(
                    "INSERT INTO chunks VALUES(?,?,?,?)",
                    (fid, i, part, vector(part).tobytes()),
                )
        if mime != "text/plain":
            with writing(DATA / "attachments" / fid, binary=True) as out:
                out.write(raw)
    return {"id": fid, "name": name, "mime": mime}


def context(ids, q, rag, excluded=()):
    docs = []
    images = []
    with connection() as db:
        for fid in ids:
            row = db.execute("SELECT * FROM files WHERE id=?", (fid,)).fetchone()
            if not row:
                raise ValueError("attachment")
            if row["mime"] == "text/plain":
                docs.append((row["name"], row["body"]))
            else:
                images.append(
                    (
                        row["mime"],
                        base64.b64encode(
                            (DATA / "attachments" / row["id"]).read_bytes()
                        ).decode(),
                    )
                )
        if rag:
            import heapq

            hidden = set(excluded)
            query = vector(q)
            matches = heapq.nlargest(
                4,
                (
                    (
                        float(np.dot(query, np.frombuffer(v, dtype=np.float32))),
                        name,
                        i,
                        text,
                    )
                    for fid, name, i, text, v in db.execute(
                        "SELECT files.id,name,part,chunks.body,vector FROM chunks JOIN files ON files.id=chunks.file"
                    )
                    if fid not in hidden
                ),
            )
            docs.extend(
                (f"{name} · {i}", body)
                for score, name, i, body in matches
                if score > 0.09
            )
    return docs, images
