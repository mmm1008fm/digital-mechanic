"""Явная воспроизводимая установка открытых моделей; запросы сеть не используют."""
import hashlib
import json
import os
from pathlib import Path

LOCK = Path(__file__).with_name("relevance-models.json")


def digest(path: Path) -> str:
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def verify(cache: Path) -> None:
    for model in json.loads(LOCK.read_text())["models"]:
        for filename, expected in model["files"].items():
            path = cache / model["directory"] / filename
            if digest(path) != expected:
                raise ValueError(f"Хеш модели не совпал: {path}")


def prepare(cache: Path) -> None:
    from huggingface_hub import hf_hub_download
    import shutil
    for model in json.loads(LOCK.read_text())["models"]:
        for filename, expected in model["files"].items():
            target = cache / model["directory"] / filename
            if target.exists() and digest(target) == expected:
                continue
            source = Path(hf_hub_download(model["repository"], filename, revision=model["revision"]))
            if digest(source) != expected:
                raise ValueError(f"Скачан неверный файл: {filename}")
            target.parent.mkdir(parents=True, exist_ok=True)
            temporary = target.with_suffix(target.suffix + ".partial")
            shutil.copyfile(source, temporary)
            temporary.replace(target)
    verify(cache)


if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cache", type=Path, default=Path(os.environ.get("DIGITAL_MECHANIC_MODEL_CACHE", "data/rag-cache")))
    parser.add_argument("--verify-only", action="store_true")
    args = parser.parse_args()
    (verify if args.verify_only else prepare)(args.cache)
