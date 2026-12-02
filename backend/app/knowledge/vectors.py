"""Vector storage helpers on top of SQLite (sqlite-vec when available, numpy otherwise)."""

import numpy as np
from sqlalchemy import text
from sqlalchemy.orm import Session

from .. import db as db_module


def pack(vector: list[float]) -> bytes:
    arr = np.asarray(vector, dtype=np.float32)
    norm = float(np.linalg.norm(arr)) or 1.0
    return (arr / norm).astype(np.float32).tobytes()


def nearest(db: Session, kb_id: str, embedding_model: str, query: list[float], limit: int) -> list[tuple[int, float]]:
    """(chunk id, cosine similarity) of the closest chunks, best first."""
    q = pack(query)
    if db_module.VECTOR_EXTENSION:
        rows = db.execute(
            text(
                "SELECT id, vec_distance_cosine(embedding, :q) AS d FROM kb_chunks "
                "WHERE kb_id = :kb AND embedding_model = :m AND embedding IS NOT NULL "
                "AND length(embedding) = length(:q) ORDER BY d LIMIT :n"
            ),
            {"q": q, "kb": kb_id, "m": embedding_model, "n": limit},
        ).all()
        return [(row[0], 1.0 - float(row[1])) for row in rows]

    qv = np.frombuffer(q, dtype=np.float32)
    best: list[tuple[int, float]] = []
    offset = 0
    while True:  # stream in batches to keep memory flat
        rows = db.execute(
            text(
                "SELECT id, embedding FROM kb_chunks WHERE kb_id = :kb AND embedding_model = :m "
                "AND embedding IS NOT NULL ORDER BY id LIMIT 2000 OFFSET :o"
            ),
            {"kb": kb_id, "m": embedding_model, "o": offset},
        ).all()
        if not rows:
            break
        offset += len(rows)
        ids = [r[0] for r in rows if len(r[1]) == len(q)]
        if not ids:
            continue
        matrix = np.stack([np.frombuffer(r[1], dtype=np.float32) for r in rows if len(r[1]) == len(q)])
        sims = matrix @ qv
        best.extend(zip(ids, sims.tolist(), strict=True))
        best = sorted(best, key=lambda x: -x[1])[:limit]
    return best
