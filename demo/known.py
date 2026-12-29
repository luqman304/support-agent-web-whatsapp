"""The search vectors of the sample texts, computed once while the Docker image is built. A free server is slow, and the demo should start soon.

    python -m demo.known
"""

import hashlib
from pathlib import Path

import numpy as np

from support.light import LightModel

FILE = Path(__file__).resolve().parents[1] / "ready" / "vectors.npz"
compute = LightModel.embed


def key(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()


def load() -> dict[str, np.ndarray]:
    if not FILE.exists():
        return {}
    with np.load(FILE) as f:
        return dict(zip(f["keys"].tolist(), f["vectors"], strict=True))


def use(known: dict[str, np.ndarray], learn: bool = False) -> None:
    """From now on the model looks here first. Only with `learn` are new texts added, so that visitors do not fill the memory."""

    def embed(self, texts: list[str], batch_size: int = 32):
        found = {t: known[key(t)] for t in texts if key(t) in known}
        new = [t for t in dict.fromkeys(texts) if t not in found]
        found.update(zip(new, compute(self, new, batch_size), strict=True))
        if learn:
            known.update((key(t), found[t]) for t in new)
        return [found[t] for t in texts]

    LightModel.embed = embed


def main() -> None:
    from .live import setup

    known = {}
    use(known, learn=True)
    _, prepare = setup("http://127.0.0.1")
    prepare()
    FILE.parent.mkdir(exist_ok=True)
    np.savez(FILE, keys=np.array(list(known)), vectors=np.array(list(known.values())))
    print(f"{len(known)} vectors")


if __name__ == "__main__":
    main()
