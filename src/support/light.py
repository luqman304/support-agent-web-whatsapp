"""Prepares the search model so that it needs about 150 MB of memory instead of 700, with the same results.

    python -m support.light /model

Run once, when the Docker image is built. The weights go into a file of their own, which the system maps instead of copying, and the word list into the compact SentencePiece format.
"""

import base64
import json
import sys
from pathlib import Path


def prepare(source: Path, target: Path) -> None:
    import onnx
    from sentencepiece import sentencepiece_model_pb2 as pb

    target.mkdir(parents=True, exist_ok=True)
    onnx.save(onnx.load(next(source.glob("*.onnx"))), target / "model.onnx", save_as_external_data=True, all_tensors_to_one_file=True, location="model.data", size_threshold=1024)
    t = json.loads((source / "tokenizer.json").read_text())
    m, kind = pb.ModelProto(), pb.ModelProto.SentencePiece
    special = {"<s>": kind.CONTROL, "</s>": kind.CONTROL, "<pad>": kind.CONTROL, "<unk>": kind.UNKNOWN, "<mask>": kind.CONTROL}
    for i, (piece, score) in enumerate(t["model"]["vocab"]):
        m.pieces.add(piece=piece, score=score, type=special.get(piece, kind.NORMAL))
        if piece in ("<s>", "</s>", "<pad>", "<unk>"):
            setattr(m.trainer_spec, {"<s>": "bos_id", "</s>": "eos_id", "<pad>": "pad_id", "<unk>": "unk_id"}[piece], i)
    m.trainer_spec.model_type = m.trainer_spec.UNIGRAM
    steps = [t["normalizer"], *t["normalizer"].get("normalizers", [])]
    m.normalizer_spec.precompiled_charsmap = base64.b64decode(next(n["precompiled_charsmap"] for n in steps if "precompiled_charsmap" in n))
    m.normalizer_spec.add_dummy_prefix = m.normalizer_spec.remove_extra_whitespaces = m.normalizer_spec.escape_whitespaces = True
    (target / "words.model").write_bytes(m.SerializeToString())
    for f in target.iterdir():
        f.chmod(0o644)  # onnx makes its file private, but in Docker the service runs as another user than the one who builds


class LightModel:
    """The same model as fastembed's, without its memory use."""

    def __init__(self, folder: Path, threads: int = 2):
        import onnxruntime as ort
        import sentencepiece as sp

        o = ort.SessionOptions()
        o.intra_op_num_threads, o.enable_cpu_mem_arena, o.enable_mem_pattern = threads, False, False
        self.session = ort.InferenceSession(str(folder / "model.onnx"), o, providers=["CPUExecutionProvider"])
        self.words = sp.SentencePieceProcessor(model_file=str(folder / "words.model"))
        self.inputs = {i.name for i in self.session.get_inputs()}

    def ids(self, text: str) -> list[int]:
        return [self.words.bos_id(), *self.words.encode(text)[:126], self.words.eos_id()]

    def embed(self, texts: list[str], batch_size: int = 32):
        import numpy as np

        for at in range(0, len(texts), batch_size):
            rows = [self.ids(t) for t in texts[at : at + batch_size]]
            size = max(map(len, rows))
            ids, mask = np.full((len(rows), size), self.words.pad_id(), dtype=np.int64), np.zeros((len(rows), size), dtype=np.int64)
            for i, r in enumerate(rows):
                ids[i, : len(r)], mask[i, : len(r)] = r, 1
            feed = {"input_ids": ids, "attention_mask": mask, "token_type_ids": np.zeros_like(ids)}
            hidden = self.session.run(None, {k: v for k, v in feed.items() if k in self.inputs})[0]
            weight = mask[:, :, None].astype(hidden.dtype)
            yield from (hidden * weight).sum(1) / weight.sum(1)


if __name__ == "__main__":
    from fastembed import TextEmbedding

    from .knowledge import MODEL

    model = TextEmbedding(MODEL, **({"cache_dir": sys.argv[2]} if len(sys.argv) > 2 else {}))
    prepare(Path(model.model._model_dir), Path(sys.argv[1]))
    print("ready:", sys.argv[1])
