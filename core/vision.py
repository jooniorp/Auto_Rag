"""사진 서류 읽기: 부모님이 카톡으로 보낸 종이 서류 사진을 Qwen OCR 모델로 글자로 바꾼다.

같은 사진은 다시 부르지 않도록 결과를 hk/cache/ocr에 저장한다(파일 이름 + 수정 시각 기준).
"""
from __future__ import annotations

import base64
import hashlib
import mimetypes
import time
from pathlib import Path

import httpx

from .settings import Settings

IMAGE_EXT = {".jpg", ".jpeg", ".png", ".webp"}
PROMPT = "사진 속 서류의 글자를 빠짐없이 그대로 옮겨 적으세요. 표는 '항목: 내용' 줄로 적고, 설명이나 요약은 덧붙이지 마세요. 한국어 그대로."


def _cache_path(s: Settings, path: Path) -> Path:
    st = path.stat()
    key = hashlib.sha1(f"{path.resolve()}|{st.st_size}|{st.st_mtime_ns}".encode()).hexdigest()[:16]
    d = s.hk_root / "cache" / "ocr"
    d.mkdir(parents=True, exist_ok=True)
    return d / f"{path.stem}_{key}.txt"


def is_cached(s: Settings, path: Path) -> bool:
    return _cache_path(s, path).exists()


def ocr_image(s: Settings, path: Path) -> tuple[str, float]:
    """(글자, 걸린 초). 캐시에서 읽으면 0초."""
    cache = _cache_path(s, path)
    if cache.exists():
        return cache.read_text(encoding="utf-8"), 0.0
    mime = mimetypes.guess_type(path.name)[0] or "image/jpeg"
    img = base64.b64encode(path.read_bytes()).decode()
    body = {
        "model": s.model_ocr,
        "messages": [{"role": "user", "content": [
            {"type": "image_url", "image_url": {"url": f"data:{mime};base64,{img}"}},
            {"type": "text", "text": PROMPT},
        ]}],
        "temperature": 0,
        "max_tokens": 2000,
    }
    t = time.time()
    for attempt in range(4):  # 429(요청 많음)·5xx면 1.5·3·6초 쉬고 다시(Agent와 겹칠 때)
        r = httpx.post(s.base_url + "/chat/completions", json=body,
                       headers={"Authorization": f"Bearer {s.api_key}"}, timeout=httpx.Timeout(120.0, connect=20.0))
        if r.status_code in (429, 500, 502, 503, 504) and attempt < 3:
            time.sleep(1.5 * (2 ** attempt))
            continue
        break
    r.raise_for_status()
    text = r.json()["choices"][0]["message"]["content"].strip()
    cache.write_text(text, encoding="utf-8")
    return text, time.time() - t
