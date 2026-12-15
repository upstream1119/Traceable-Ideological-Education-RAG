"""Serve an existing local BGE snapshot over a loopback-only endpoint."""

import argparse
import os
from pathlib import Path
from threading import Lock

import uvicorn
from fastapi import FastAPI
from pydantic import BaseModel, Field


class EncodeRequest(BaseModel):
    query: str = Field(min_length=1, max_length=4096)


class DocumentBatch(BaseModel):
    texts: list[str] = Field(min_length=1, max_length=16)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("snapshot", type=Path)
    args = parser.parse_args()
    if not args.snapshot.is_dir():
        parser.error("snapshot 必须指向本地模型目录")
    os.environ.update(HF_HUB_OFFLINE="1", TRANSFORMERS_OFFLINE="1")
    import torch
    from sentence_transformers import SentenceTransformer

    torch.set_num_threads(4)
    model = SentenceTransformer(str(args.snapshot.resolve()), device="cpu", local_files_only=True)
    lock = Lock()
    app = FastAPI()
    prefix = "为这个句子生成表示以用于检索相关文章："

    @app.get("/model")
    def model_info():
        return {"snapshot": args.snapshot.name}

    @app.post("/encode-documents")
    def encode_documents(request: DocumentBatch):
        with lock:
            vectors = model.encode(request.texts, batch_size=16, normalize_embeddings=True)
        return {"snapshot": args.snapshot.name, "vectors": vectors.tolist()}

    @app.post("/encode")
    def encode(request: EncodeRequest):
        with lock:
            vector = model.encode([prefix + request.query], normalize_embeddings=True)[0]
        return {"snapshot": args.snapshot.name, "query_prefix": prefix, "vector": vector.tolist()}

    uvicorn.run(app, host="127.0.0.1", port=18196)


if __name__ == "__main__":
    main()
