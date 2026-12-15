"""Use the loopback BGE encoder and the matching offline-built FAISS index."""

from functools import lru_cache
from hashlib import sha256
import json
import os
from pathlib import Path
from urllib.request import ProxyHandler, Request, build_opener

import numpy as np

from src.vector.faiss_store import FaissVectorStore, build_embedding_text


class LocalVectorUnavailable(RuntimeError):
    """The configured V1.1 vector route cannot be served."""


def encode_local_bge(query, *, dimension, query_prefix):
    try:
        request = Request("http://127.0.0.1:18196/encode",
                          data=json.dumps({"query": query}).encode("utf-8"),
                          headers={"Content-Type": "application/json"})
        with build_opener(ProxyHandler({})).open(request, timeout=10) as response:
            encoded = json.loads(response.read(64 * 1024))
        vector = np.asarray(encoded["vector"], dtype=np.float32)
        norm = np.linalg.norm(vector)
        if (not encoded["snapshot"] or encoded["query_prefix"] != query_prefix
                or vector.shape != (dimension,) or not np.isfinite(vector).all()
                or not np.isfinite(norm) or norm <= 0):
            raise ValueError("BGE encoder response violates its contract")
        return encoded["snapshot"], vector
    except (OSError, ValueError, TypeError, KeyError, RuntimeError) as exc:
        raise LocalVectorUnavailable("本地 BGE 编码器不可用") from exc


@lru_cache(maxsize=1)
def load_index(directory):
    inputs_path = directory / "inputs.json"
    manifest = json.loads((directory / "embedding.json").read_text(encoding="utf-8"))
    inputs_bytes = inputs_path.read_bytes()
    if sha256(inputs_bytes).hexdigest() != manifest["inputs_sha256"]:
        raise ValueError("BGE index input digest mismatch")
    inputs = json.loads(inputs_bytes)["documents"]
    metadata_path = directory / "metadata.json"
    records = json.loads(metadata_path.read_text(encoding="utf-8"))
    if inputs != [{"id": row["id"], "text": build_embedding_text(row)} for row in records]:
        raise ValueError("BGE index metadata mismatch")
    store = FaissVectorStore.load(directory / "index.faiss", metadata_path)
    if store.dimension != manifest["dimension"]:
        raise ValueError("BGE index dimension mismatch")
    return store, manifest, records


def retrieve_local_bge(query, corpus, top_k):
    if not query:
        return []
    try:
        directory = os.environ["DACHUANG_BGE_INDEX_DIR"]
        store, manifest, records = load_index(Path(directory).resolve())
        fields = ("id", "title", "text", "source", "citation")
        if len(records) != len(corpus) or any(
            any(saved[field] != current[field] for field in fields)
            or build_embedding_text(saved) != build_embedding_text(current)
            for saved, current in zip(records, corpus)
        ):
            raise ValueError("BGE index does not match current corpus")
        snapshot, vector = encode_local_bge(query, dimension=store.dimension,
                                            query_prefix=manifest["query_prefix"])
        if snapshot != manifest["snapshot"]:
            raise ValueError("BGE encoder does not match the index")
        return store.search(vector, top_k)
    except (OSError, ValueError, TypeError, KeyError, RuntimeError) as exc:
        raise LocalVectorUnavailable("本地 BGE 编码器或教材向量索引不可用") from exc
