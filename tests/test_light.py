"""The small form of the search model must give the same results as the original."""

import os
from pathlib import Path

import numpy as np
from fastembed import TextEmbedding
from tokenizers import Tokenizer

from demo import known
from sandbox.vendors import CONVERSATIONS
from shop.site import PRODUCTS
from support import settings
from support.knowledge import MODEL, policy_chunks, product_chunks
from support.light import LightModel, prepare
from tests.conftest import CACHE

ODD = ["Où est ma commande n° 10234 ? 😀 «Été»", "ｆｕｌｌ width ﬁne", "  two  spaces\n\tand tab ", "中文 mixed العربية", "", "a" * 300]


def test_same_words_and_same_vectors(tmp_path, monkeypatch):
    cache = os.environ.get("FASTEMBED_CACHE") or (str(CACHE) if CACHE.exists() else None)
    original = TextEmbedding(MODEL, cache_dir=cache, threads=4)
    source = Path(original.model._model_dir)
    prepare(source, tmp_path)
    assert {f.stat().st_mode & 0o777 for f in tmp_path.iterdir()} == {0o644}  # another user must be able to read them
    light, words = LightModel(tmp_path, 4), Tokenizer.from_file(str(source / "tokenizer.json"))
    words.enable_truncation(128), words.no_padding()
    chunks = policy_chunks(settings.load({}).policies, "") + product_chunks(list(PRODUCTS.values()), "")
    every = [c["text"] for c in chunks] + [t["say"] for c in CONVERSATIONS.values() for t in c["turns"]] + ODD
    assert not [t for t in every if words.encode(t).ids != light.ids(t)]
    some = every[::4] + ODD
    a, b = (np.array(list(m.embed(some))) for m in (original, light))
    assert np.min(np.sum(a * b, axis=1) / np.linalg.norm(a, axis=1) / np.linalg.norm(b, axis=1)) > 0.9999

    # the demo computes its sample texts once and looks them up afterwards
    monkeypatch.setattr(LightModel, "embed", known.compute)
    stored = {}
    known.use(stored, learn=True)
    first = np.array(list(light.embed(some)))
    known.use(stored)
    assert np.allclose(first, b) and len(stored) == len(set(some))
    light.embed(["a visitor's question"])
    assert len(stored) == len(set(some))  # not kept
    light.session = None
    assert np.array_equal(first, np.array(light.embed(some)))  # nothing is computed
