"""Optional, offline Qwen3-VL text token counts for the memory study only."""

from __future__ import annotations

import hashlib
import json
import shutil
import subprocess
from collections.abc import Iterable
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BINARY = ROOT / ".local/llama-b13805/llama-tokenize"
MODEL = ROOT / ".models/Qwen3VL-4B-Instruct-Q4_K_M.gguf"
WEIGHTS_SHA256 = "66358cb18bb6b3b1b6675aa412c7a88ef01d228f481184d13668e5201c730a0a"
Counts = dict[str, int]


def digest(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()


def encode(text: str, binary: str) -> int:
    """One unambiguous UTF-8 string per subprocess. No chat template or special tokens."""
    result = subprocess.run(
        [
            binary,
            "-m",
            str(MODEL),
            "--offline",
            "--device",
            "none",
            "-t",
            "1",
            "--no-parse-special",
            "--no-bos",
            "--no-escape",
            "--stdin",
            "--ids",
        ],
        input=text.encode(),
        capture_output=True,
        check=True,
        timeout=90,
    )
    ids = json.loads(result.stdout)
    if not isinstance(ids, list) or not ids or not all(type(i) is int and i >= 0 for i in ids):
        raise ValueError("分词工具没有返回有效的 Token 列表")
    return len(ids)


def count_texts(texts: Iterable[str]) -> Counts:
    executable = shutil.which(str(BINARY)) or shutil.which("llama-tokenize")
    if not executable or not MODEL.is_file():
        raise ValueError("需要配套的 llama-tokenize 和已下载的 Qwen3-VL GGUF")
    with MODEL.open("rb") as stream:
        if hashlib.file_digest(stream, "sha256").hexdigest() != WEIGHTS_SHA256:
            raise ValueError("模型文件与指定的 Qwen3-VL-4B-Instruct Q4_K_M 不符")
    unique = {digest(text): text for text in texts}
    counts = {}
    for index, (key, value) in enumerate(unique.items(), 1):
        counts[key] = encode(value, executable)
        if index % 10 == 0 or index == len(unique):
            print("独立文本分词", index, "/", len(unique), flush=True)
    return counts


def archived(texts: Iterable[str], stored: Path) -> Counts:
    """Without model files we can check text identity and reuse the recorded counts."""
    data = json.loads(stored.read_bytes())
    if (
        not isinstance(data, dict)
        or data.get("model_sha256") != WEIGHTS_SHA256
        or not isinstance(values := data.get("tokens_by_text_sha256"), dict)
        or set(values) != {digest(t) for t in texts}
        or not all(type(n) is int and n > 0 for n in values.values())
    ):
        raise ValueError("已记录的分词计数与重建的决策文本不匹配")
    return values


def dump(counts: Counts) -> str:
    data = {"model_sha256": WEIGHTS_SHA256, "tokens_by_text_sha256": counts}
    return json.dumps(data, indent=2, sort_keys=True) + "\n"
