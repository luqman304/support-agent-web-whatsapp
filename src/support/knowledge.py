"""The search index: policies from config/policies, products from the shop. Stored in Postgres with pgvector."""

import hashlib
import re
from pathlib import Path

import numpy as np
from psycopg.types.json import Jsonb

MODEL = "sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2"  # small, runs on the server, French and English in one space


class Embedder:
    def __init__(self, cache: str = "", light: str = ""):
        """`light`: the folder made by support.light, which needs less memory."""
        if light:
            from .light import LightModel

            self.model = LightModel(Path(light))
        else:
            from fastembed import TextEmbedding

            self.model = TextEmbedding(MODEL, threads=2, **({"cache_dir": cache} if cache else {}))

    def __call__(self, texts: list[str]) -> np.ndarray:
        v = np.array(list(self.model.embed(texts)))
        return v / np.linalg.norm(v, axis=1, keepdims=True)


def vector(v) -> str:
    return "[" + ",".join(f"{x:.6f}" for x in v) + "]"


def policy_chunks(policies: dict[str, str], shop: str) -> list[dict]:
    out = []
    for name, text in policies.items():
        title = re.search(r"^# (.+)$", text, re.M)[1].strip()
        french = re.search(r"^French: (.+)$", text, re.M)
        for part in re.split(r"^## ", text, flags=re.M)[1:]:
            heading, _, body = part.partition("\n")
            titles = {"en": title, "fr": french[1].strip() if french else title}
            out.append({"id": f"{title} › {heading.strip()}", "titles": titles, "url": f"{shop}/policies/{name}", "text": body.strip()})
    return out


def product_chunks(products: list[dict], shop: str) -> list[dict]:
    out = []
    for p in products:
        stock = "In stock." if p["stock"] else "Out of stock."
        text = f"Product id: {p['id']}. Category: {p['category']}. Price: {p['price']:.2f} euros. {stock} {p['description']} {p['details']}"
        out.append({"id": f"Product › {p['name']}", "titles": {"en": p["name"], "fr": p["name"]}, "url": f"{shop}/products/{p['id']}", "text": text})
    return out


class Knowledge:
    def __init__(self, db, embed):
        self.db, self.embed = db, embed

    def sync(self, chunks: list[dict], prefix: str = "") -> int:
        """Makes the index equal to these documents. Only new or changed ones are computed again. With a prefix, other documents are left alone."""
        for c in chunks:
            c["hash"] = hashlib.sha256(f"{MODEL}|{c['titles']}|{c['url']}|{c['text']}".encode()).hexdigest()
        have = {r["id"]: r["hash"] for r in self.db.rows("SELECT id, hash FROM chunks") if (r["id"].startswith("Product › ")) == (prefix == "Product › ")}
        new = [c for c in chunks if have.get(c["id"]) != c["hash"]]
        gone = [i for i in have if i not in {c["id"] for c in chunks}]
        vectors = self.embed([f"{c['id']}\n{c['text']}" for c in new]) if new else []
        with self.db.transaction() as t:
            for c, v in zip(new, vectors, strict=True):
                t.execute(
                    "INSERT INTO chunks VALUES (%s,%s,%s,%s,%s,%s::vector) ON CONFLICT (id) DO UPDATE SET titles=excluded.titles, url=excluded.url, text=excluded.text, hash=excluded.hash, embedding=excluded.embedding",
                    (c["id"], Jsonb(c["titles"]), c["url"], c["text"], c["hash"], vector(v)),
                )
            if gone:
                t.execute("DELETE FROM chunks WHERE id = ANY(%s)", (gone,))
        return len(new) + len(gone)

    def search(self, texts: list[str], limit: int = 8) -> list[dict]:
        """Each sentence searches on its own, because one message often asks two things."""
        parts = [p.strip() for t in texts for p in [t, *re.split(r"(?<=[.?!])\s+|\n+", t)] if len(p.strip()) > 3]
        parts = list(dict.fromkeys(parts))[:12] or ["?"]
        # Every row is compared. That is exact, and fast enough up to about ten thousand sections.
        return self.db.rows(
            "SELECT id, titles, url, text FROM chunks, unnest(%s::vector[]) AS q GROUP BY id ORDER BY min(embedding <=> q) LIMIT %s",
            [vector(v) for v in self.embed(parts)],
            limit,
        )
