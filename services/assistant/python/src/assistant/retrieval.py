"""Hybrid retrieval over the knowledge corpus: keyword (BM25) and vector search, fused with
reciprocal rank fusion, then reranked. Every hit carries its source id for citation, and a tenant
sees platform documents plus its own, never another tenant's.
"""
from __future__ import annotations

import hashlib
import math
import pathlib
import re
from collections import Counter
from dataclasses import dataclass, field
from typing import Callable, Protocol

import yaml

WORD = re.compile(r"[a-z0-9_]+")
STOP = set("a an and are as at be by for from has in is it its of on or that the this to was were will with not no".split())


def tokens(s: str) -> list[str]:
    return [t for t in WORD.findall(s.lower()) if t not in STOP]


@dataclass
class Chunk:
    id: str
    doc_id: str
    title: str
    text: str
    tenant: str = "*"  # "*" is a platform document visible to every tenant
    kind: str = "playbook"
    vector: list[float] = field(default_factory=list)


@dataclass
class Hit:
    chunk: Chunk
    score: float


class Embedder(Protocol):
    def __call__(self, texts: list[str]) -> list[list[float]]: ...


def hashing_embedder(dim: int = 256) -> Embedder:
    """Deterministic bag-of-words embedding for tests and offline evals. Production uses Bedrock."""

    def embed(texts: list[str]) -> list[list[float]]:
        out = []
        for t in texts:
            v = [0.0] * dim
            for tok in tokens(t):
                h = int(hashlib.blake2b(tok.encode(), digest_size=4).hexdigest(), 16)
                v[h % dim] += 1.0 if h & 1 else -1.0
            n = math.sqrt(sum(x * x for x in v)) or 1.0
            out.append([x / n for x in v])
        return out

    return embed


def load_corpus(*dirs: pathlib.Path) -> list[Chunk]:
    """Markdown files with optional front matter (id, title, kind, tenant), split on paragraphs."""
    chunks: list[Chunk] = []
    for d in dirs:
        for path in sorted(d.glob("*.md")):
            raw = path.read_text()
            meta: dict = {}
            if raw.startswith("---"):
                _, fm, raw = raw.split("---", 2)
                meta = yaml.safe_load(fm) or {}
            title = meta.get("title") or next((l.lstrip("# ").strip() for l in raw.splitlines() if l.startswith("#")), path.stem)
            doc_id = meta.get("id") or path.stem
            parts = [p.strip() for p in re.split(r"\n\s*\n", raw) if p.strip() and not p.strip().startswith("#")]
            # Keep paragraphs together up to ~900 characters so a chunk is a complete thought.
            buf: list[str] = []
            n = 0
            for p in parts + [""]:
                if (sum(len(b) for b in buf) + len(p) > 900 or not p) and buf:
                    chunks.append(Chunk(f"{doc_id}#{n}", doc_id, title, "\n\n".join(buf), meta.get("tenant", "*"), meta.get("kind", "reference")))
                    buf, n = [], n + 1
                if p:
                    buf.append(p)
    return chunks


class Index:
    def __init__(self, chunks: list[Chunk], embed: Embedder, reranker: Callable[[str, list[Hit]], list[Hit]] | None = None):
        self.chunks = chunks
        self.embed = embed
        self.reranker = reranker
        for c, v in zip(chunks, embed([f"{c.title}\n{c.text}" for c in chunks])):
            c.vector = v
        self._tf = [Counter(tokens(f"{c.title} {c.text}")) for c in chunks]
        self._len = [sum(tf.values()) for tf in self._tf]
        self._avg = sum(self._len) / max(len(self._len), 1)
        df: Counter = Counter()
        for tf in self._tf:
            df.update(tf.keys())
        n = len(chunks)
        self._idf = {t: math.log(1 + (n - f + 0.5) / (f + 0.5)) for t, f in df.items()}

    def _visible(self, tenant: str) -> list[int]:
        return [i for i, c in enumerate(self.chunks) if c.tenant in ("*", tenant)]

    def keyword(self, query: str, tenant: str, k: int = 10) -> list[Hit]:
        q = tokens(query)
        scores = []
        for i in self._visible(tenant):
            tf, ln = self._tf[i], self._len[i]
            s = sum(self._idf.get(t, 0) * tf[t] * 2.2 / (tf[t] + 1.2 * (0.25 + 0.75 * ln / self._avg)) for t in q if t in tf)
            if s > 0:
                scores.append(Hit(self.chunks[i], s))
        return sorted(scores, key=lambda h: h.score, reverse=True)[:k]

    def vector(self, query: str, tenant: str, k: int = 10) -> list[Hit]:
        qv = self.embed([query])[0]
        hits = [Hit(self.chunks[i], sum(a * b for a, b in zip(qv, self.chunks[i].vector))) for i in self._visible(tenant)]
        return sorted(hits, key=lambda h: h.score, reverse=True)[:k]

    def search(self, query: str, tenant: str, k: int = 4, rrf_k: int = 60) -> list[Hit]:
        fused: dict[str, float] = {}
        by_id: dict[str, Chunk] = {}
        for ranked in (self.keyword(query, tenant, 20), self.vector(query, tenant, 20)):
            for rank, h in enumerate(ranked):
                fused[h.chunk.id] = fused.get(h.chunk.id, 0) + 1 / (rrf_k + rank + 1)
                by_id[h.chunk.id] = h.chunk
        hits = sorted((Hit(by_id[i], s) for i, s in fused.items()), key=lambda h: h.score, reverse=True)[: max(k * 3, 10)]
        if self.reranker:
            hits = self.reranker(query, hits)
        return hits[:k]
