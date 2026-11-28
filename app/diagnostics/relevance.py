"""Локальная оценка релевантности вопроса и исходного утверждения на CPU."""

import logging
import math
import os
import time
from functools import lru_cache
from pathlib import Path

import numpy as np

log = logging.getLogger(__name__)
# Порог нейтрального logit; применимость проверяется отдельно.
MIN_RELEVANCE = 0.0
MAX_WINDOWS = 32


def accepts(score: float) -> bool:
    """Неконечная или слабая оценка не подтверждает ответ."""
    return math.isfinite(score) and score >= MIN_RELEVANCE


class CrossEncoder:
    def __init__(self, path: Path, filename: str, batch_size: int = 8):
        import onnxruntime as ort
        from tokenizers import Tokenizer

        self.tokenizer = Tokenizer.from_file(str(path / "tokenizer.json"))
        self.max_length, self.stride = 128, 32
        self.query_tokenizer = Tokenizer.from_file(str(path / "tokenizer.json"))
        self.query_tokenizer.no_truncation()
        self.query_tokenizer.no_padding()
        self.tokenizer.enable_truncation(max_length=self.max_length, stride=self.stride, strategy="only_second")
        self.tokenizer.no_padding()
        self.batch_size = batch_size
        options = ort.SessionOptions()
        options.intra_op_num_threads = 4
        options.inter_op_num_threads = 1
        options.add_session_config_entry("session.intra_op.allow_spinning", "0")
        self.session = ort.InferenceSession(str(path / "onnx" / filename), options,
                                           providers=["CPUExecutionProvider"])

    def score(self, question: str, texts: list[str]) -> list[float]:
        budget = (self.max_length - self.tokenizer.num_special_tokens_to_add(is_pair=True)
                  - len(self.query_tokenizer.encode(question, add_special_tokens=False).ids))
        if budget <= self.stride:
            return [-float("inf")] * len(texts)
        eligible = [index for index, item in enumerate(self.query_tokenizer.encode_batch(texts, add_special_tokens=False))
                    if 1 + math.ceil(max(0, len(item.ids) - budget) / (budget - self.stride)) <= MAX_WINDOWS]
        encoded = self.tokenizer.encode_batch([(question, texts[index]) for index in eligible])
        windows = [(index, part) for index, item in zip(eligible, encoded, strict=True)
                   if len(item.overflowing) < MAX_WINDOWS for part in [item, *item.overflowing]]
        windows.sort(key=lambda item: len(item[1].ids))
        values = [-float("inf")] * len(texts)
        names = {item.name for item in self.session.get_inputs()}
        for start in range(0, len(windows), self.batch_size):
            batch = windows[start:start + self.batch_size]
            width = max(len(item.ids) for _, item in batch)
            inputs = {"input_ids": np.array([x.ids + [1] * (width - len(x.ids)) for _, x in batch], dtype=np.int64),
                      "attention_mask": np.array([x.attention_mask + [0] * (width - len(x.ids)) for _, x in batch], dtype=np.int64)}
            if "token_type_ids" in names:
                inputs["token_type_ids"] = np.array([x.type_ids + [0] * (width - len(x.ids)) for _, x in batch], dtype=np.int64)
            for (index, _), value in zip(batch, self.session.run(None, inputs)[0].reshape(-1), strict=True):
                values[index] = max(values[index], float(value))
        return values


class Relevance:
    def __init__(self, cache: Path):
        self.first = CrossEncoder(cache / "cross-encoder", "model_quint8_avx2.onnx")
        # Одна пара в GTE: динамическая квантизация не зависит от соседей batch.
        self.final = CrossEncoder(cache / "gte-cross-encoder", "model_quantized.onnx", 1)

    def score(self, question: str, texts: list[str]) -> list[float]:
        if getattr(self, "disabled", False):
            return [-float("inf")] * len(texts)
        coarse = self.first.score(question, texts)
        best = sorted(range(len(texts)), key=lambda i: -coarse[i])[:8]
        result = [-float("inf")] * len(texts)
        for i, value in zip(best, self.final.score(question, [texts[i] for i in best]), strict=True):
            result[i] = value
        return result


MIN_FREE_MB = 2600


def free_memory_mb() -> list[int]:
    """Свободная память хоста и запас до лимита контейнера, МБ. Пусто, если узнать не удалось."""
    found = []
    try:
        for line in Path("/proc/meminfo").read_text(encoding="ascii").splitlines():
            if line.startswith("MemAvailable:"):
                found.append(int(line.split()[1]) // 1024)
        limit = Path("/sys/fs/cgroup/memory.max").read_text(encoding="ascii").strip()
        if limit != "max":
            used = int(Path("/sys/fs/cgroup/memory.current").read_text(encoding="ascii"))
            found.append((int(limit) - used) // (1024 * 1024))
    except (OSError, ValueError):
        pass
    return found


def checks_exact() -> bool:
    """Перепроверять ли моделью ответ точного пути. По умолчанию нет: он остаётся таким же, как без моделей."""
    return os.environ.get("DIGITAL_MECHANIC_RELEVANCE_EXACT", "keep") == "check"


def enough_memory() -> bool:
    """Модели занимают около 2,3 ГБ. На малом сервере их загрузка уронит приложение: тогда работает точный путь."""
    need = int(os.environ.get("DIGITAL_MECHANIC_RELEVANCE_MIN_FREE_MB", MIN_FREE_MB))
    free = free_memory_mb()
    return not free or min(free) >= need


@lru_cache(maxsize=1)
def scorer():
    try:
        cache = Path(os.environ.get("DIGITAL_MECHANIC_MODEL_CACHE", "data/rag-cache"))
        if not enough_memory():
            log.warning("Модель релевантности не загружена: мало свободной памяти (%s МБ)", free_memory_mb())
            return None
        from app.diagnostics.relevance_setup import verify
        verify(cache)
        return Relevance(cache)
    except Exception as exc:
        log.warning("Модель релевантности недоступна (%s)", type(exc).__name__)
        return None


def switched_off() -> bool:
    """DIGITAL_MECHANIC_RELEVANCE=off возвращает прежний путь: совпадение всех слов вопроса в одной выдержке."""
    return os.environ.get("DIGITAL_MECHANIC_RELEVANCE", "on").strip().casefold() in {"off", "0", "false", "no"}


def active():
    """Готовая модель релевантности или None: выключена, не установлена или не прогрелась."""
    if switched_off():
        return None
    model = scorer()
    if model is None or getattr(model, "disabled", False):
        return None
    return model


def startup() -> dict[str, str | float]:
    """Подготовить локальный ответчик до ASGI ready, без установки моделей."""
    mode = os.environ.get("DIGITAL_MECHANIC_RERANKER_STARTUP", "auto")
    if mode not in {"auto", "required", "off"}:
        raise ValueError("DIGITAL_MECHANIC_RERANKER_STARTUP: допустимы auto, required, off")
    if mode == "off" or switched_off():
        return {"status": "disabled", "seconds": 0.0}
    started = time.perf_counter()
    model = scorer()
    if model is not None:
        try:
            # Оба этапа выполняют инференс, включая отложенные аллокации ONNX.
            values = model.score("Какое давление указано?", ["Давление составляет 100 кПа."])
            if len(values) != 1 or not math.isfinite(values[0]):
                raise RuntimeError("Некорректный результат прогрева reranker")
            from app.diagnostics.answerability import morphology
            morphology()
        except Exception as exc:
            # Ошибка прогрева не скрывается за статусом ready.
            model.disabled = True
            if mode == "required":
                raise RuntimeError("Не удалось прогреть локальный reranker") from None
            log.warning("Прогрев reranker не выполнен (%s)", type(exc).__name__)
            return {"status": "unavailable", "seconds": time.perf_counter() - started}
        status = "ready"
    else:
        if mode == "required":
            raise RuntimeError("Локальный reranker недоступен; проверьте установку моделей")
        status = "unavailable"
    result = {"status": status, "seconds": time.perf_counter() - started}
    log.info("Локальный reranker: %s, %.3f с", status, result["seconds"])
    return result
