"""Local sentence embeddings (all-MiniLM-L6-v2, ONNX, 384 dimensions). No provider quota is spent on cache lookups."""
import asyncio
from collections import OrderedDict
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import numpy as np

from .config import get_settings

MAX_TOKENS = 256


class Embedder:
    """Micro-batches concurrent requests so a burst shares one inference call."""

    def __init__(self, model_dir: str, threads: int = 1):
        import onnxruntime as ort
        from tokenizers import Tokenizer

        d = Path(model_dir)
        self.tok = Tokenizer.from_file(str(d / "tokenizer.json"))
        self.tok.enable_truncation(MAX_TOKENS)
        self.tok.enable_padding()
        so = ort.SessionOptions()
        so.intra_op_num_threads = threads
        so.inter_op_num_threads = 1
        self.sess = ort.InferenceSession(str(d / "model.onnx"), so, providers=["CPUExecutionProvider"])
        self.pool = ThreadPoolExecutor(1, thread_name_prefix="embed")
        self.lru: OrderedDict[str, np.ndarray] = OrderedDict()
        self.queue: list[tuple[str, asyncio.Future]] = []
        self.running = False

    def encode(self, texts: list[str]) -> np.ndarray:
        enc = self.tok.encode_batch(texts)
        ids = np.array([e.ids for e in enc], dtype=np.int64)
        mask = np.array([e.attention_mask for e in enc], dtype=np.int64)
        hidden = self.sess.run(None, {"input_ids": ids, "attention_mask": mask, "token_type_ids": np.zeros_like(ids)})[0]
        m = mask[..., None].astype(np.float32)
        v = (hidden * m).sum(1) / np.clip(m.sum(1), 1e-9, None)
        return v / np.clip(np.linalg.norm(v, axis=1, keepdims=True), 1e-9, None)

    async def embed(self, text: str) -> np.ndarray:
        hit = self.lru.get(text)
        if hit is not None:
            self.lru.move_to_end(text)
            return hit
        fut = asyncio.get_running_loop().create_future()
        self.queue.append((text, fut))
        if not self.running:
            self.running = True
            self._task = asyncio.create_task(self._drain())
        return await fut

    async def _drain(self) -> None:
        loop = asyncio.get_running_loop()
        try:
            while self.queue:
                batch, self.queue = self.queue[:16], self.queue[16:]
                try:
                    vecs = await loop.run_in_executor(self.pool, self.encode, [t for t, _ in batch])
                except Exception as e:  # noqa: BLE001 - propagate to every waiter
                    for _, f in batch:
                        if not f.done():
                            f.set_exception(e)
                    continue
                for (t, f), v in zip(batch, vecs, strict=True):
                    self.lru[t] = v
                    if len(self.lru) > 4096:
                        self.lru.popitem(last=False)
                    if not f.done():
                        f.set_result(v)
        finally:
            self.running = False


_embedder: Embedder | None = None


def get_embedder() -> Embedder:
    global _embedder
    if _embedder is None:
        s = get_settings()
        _embedder = Embedder(s.embed_model_dir, s.embed_threads)
    return _embedder


def pg_vector(v: np.ndarray) -> str:
    return "[" + ",".join(f"{x:.6f}" for x in v) + "]"
