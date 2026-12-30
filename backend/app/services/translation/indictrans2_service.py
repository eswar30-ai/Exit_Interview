"""Optional Indian-language-to-English translation via AI4Bharat IndicTrans2."""

from __future__ import annotations

import importlib.util
from typing import Sequence

from app.core.config import get_settings
from app.services.gpu_manager import release_gpu_memory, resolve_compute_device

# FLORES-200 script-qualified codes expected by ai4bharat/indictrans2-indic-en-1B
ISO_TO_FLORES200: dict[str, str] = {
    "te": "tel_Telu",
    "hi": "hin_Deva",
    "ta": "tam_Taml",
    "kn": "kan_Knda",
    "ml": "mal_Mlym",
    "mr": "mar_Deva",
    "bn": "ben_Beng",
    "gu": "guj_Gujr",
    "pa": "pan_Guru",
    "or": "ory_Orya",
    "as": "asm_Beng",
    "ur": "urd_Arab",
}


class TranslationError(RuntimeError):
    """Raised when IndicTrans2 translation cannot execute or fails."""


def _ensure_transformers_compat() -> None:
    """Restore `PreTrainedTokenizerBase` on `transformers.tokenization_utils` for transformers 5.x."""
    import transformers.tokenization_utils as tu

    if not hasattr(tu, "PreTrainedTokenizerBase"):
        from transformers.tokenization_utils_base import PreTrainedTokenizerBase

        tu.PreTrainedTokenizerBase = PreTrainedTokenizerBase


class IndicTrans2Service:
    """Local `ai4bharat/indictrans2-indic-en-1B` translator with strict GPU unload."""

    def __init__(self, *, model_name: str | None = None, device: str | None = None) -> None:
        settings = get_settings()
        self.model_name = model_name or settings.INDICTRANS2_MODEL
        self.device = resolve_compute_device(device or settings.STT_DEVICE)
        self._tokenizer = None
        self._model = None
        self._processor = None

    def is_operational(self) -> bool:
        return (
            importlib.util.find_spec("transformers") is not None
            and importlib.util.find_spec("torch") is not None
            and importlib.util.find_spec("IndicTransToolkit") is not None
        )

    def supports_source_language(self, iso_code: str) -> bool:
        return iso_code.lower() in ISO_TO_FLORES200

    def load(self) -> None:
        if self._model is not None:
            return
        if not self.is_operational():
            raise TranslationError(
                "IndicTrans2 requires `transformers`, `torch`, and `IndicTransToolkit`."
            )

        _ensure_transformers_compat()

        import torch
        from IndicTransToolkit import IndicProcessor
        from transformers import AutoModelForSeq2SeqLM, AutoTokenizer

        self._tokenizer = AutoTokenizer.from_pretrained(self.model_name, trust_remote_code=True)
        dtype = torch.float16 if self.device == "cuda" else torch.float32
        self._model = AutoModelForSeq2SeqLM.from_pretrained(
            self.model_name,
            trust_remote_code=True,
            torch_dtype=dtype,
        ).to(self.device)
        self._processor = IndicProcessor(inference=True)

    def unload(self) -> None:
        if self._model is not None or self._tokenizer is not None:
            del self._model
            del self._tokenizer
            del self._processor
            self._model = None
            self._tokenizer = None
            self._processor = None
            release_gpu_memory("IndicTrans2Service")

    def translate_batch(
        self,
        texts: Sequence[str],
        *,
        source_language: str,
        target_language: str = "en",
        batch_size: int = 8,
    ) -> list[str]:
        """Translate Indian-language sentences to English while preserving order."""
        if not texts:
            return []
        src_norm = source_language.strip().lower()
        if src_norm == "en":
            return list(texts)
        if target_language.strip().lower() != "en":
            raise TranslationError("IndicTrans2 Indic-En service only translates to English ('en').")

        src_flores = ISO_TO_FLORES200.get(src_norm)
        if not src_flores:
            raise TranslationError(f"Unsupported IndicTrans2 source language: '{source_language}'.")

        self.load()
        assert self._model is not None and self._tokenizer is not None and self._processor is not None

        import torch

        tgt_flores = "eng_Latn"
        results: list[str] = []
        try:
            for start in range(0, len(texts), batch_size):
                chunk = list(texts[start : start + batch_size])
                preprocessed = self._processor.preprocess_batch(
                    chunk, src_lang=src_flores, tgt_lang=tgt_flores
                )
                inputs = self._tokenizer(
                    preprocessed,
                    padding="longest",
                    truncation=True,
                    max_length=256,
                    return_tensors="pt",
                ).to(self.device)
                with torch.no_grad():
                    generated = self._model.generate(
                        **inputs,
                        num_beams=5,
                        num_return_sequences=1,
                        max_length=256,
                    )
                decoded = self._tokenizer.batch_decode(generated, skip_special_tokens=True)
                postprocessed = self._processor.postprocess_batch(decoded, lang=tgt_flores)
                results.extend([str(item).strip() for item in postprocessed])
            return results
        finally:
            self.unload()
