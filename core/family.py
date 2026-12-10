"""부모님 서류함(가상 인물 폴더) 읽기."""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Callable

IMAGE_EXT = {".jpg", ".jpeg", ".png", ".webp"}
TEXT_EXT = {".md", ".txt"}

# 모두 가상 인물. 지역은 시·도 + 구로 적는다(부산 중구 같은 같은 이름 구를 걸러 내기 위해).
PERSONAS = {
    # 화면 카드 순서 = 이 순서(할머니 → 어머니 → 아버지)
    "persona_c_gangbuk": {"label": "강북구 할머니 최복례 (가상, 100세)", "region": "서울특별시 강북구", "who": "할머니",
                          "name": "최복례", "facts": "100세 · 아들 내외와 함께 사심", "avatar": "👵"},
    "persona_a_junggu": {"label": "중구 어머니 이순옥 (가상, 77세)", "region": "서울특별시 중구", "who": "어머니",
                         "name": "이순옥", "facts": "77세 · 퇴원 후 혼자 계심", "avatar": "👩‍🦳"},
    "persona_b_dobong": {"label": "도봉구 아버지 박영철 (가상, 82세)", "region": "서울특별시 도봉구", "who": "아버지",
                         "name": "박영철", "facts": "82세 · 장기요양 3등급", "avatar": "👴"},
}


@dataclass
class FamilyDoc:
    name: str
    text: str
    mtime: float
    kind: str = "text"  # text | photo
    path: Path | None = None
    ocr_sec: float = 0.0


def list_docs(root: Path, persona: str, ocr: Callable[[Path], tuple[str, float]] | None = None) -> list[FamilyDoc]:
    """텍스트 서류는 그대로, 사진 서류는 ocr(path)로 글자를 읽는다(ocr이 없으면 사진은 건너뜀)."""
    folder = root / persona
    docs = []
    for p in sorted(folder.glob("*")):
        if not p.is_file():
            continue
        ext = p.suffix.lower()
        if ext in TEXT_EXT:
            docs.append(FamilyDoc(p.name, p.read_text(encoding="utf-8"), p.stat().st_mtime, path=p))
        elif ext in IMAGE_EXT and ocr is not None:
            text, sec = ocr(p)
            docs.append(FamilyDoc(p.name, text, p.stat().st_mtime, kind="photo", path=p, ocr_sec=sec))
    return docs


def image_files(root: Path, persona: str) -> list[Path]:
    return [p for p in sorted((root / persona).glob("*")) if p.is_file() and p.suffix.lower() in IMAGE_EXT]


def docs_block(docs: list[FamilyDoc]) -> str:
    def head(d: FamilyDoc) -> str:
        return f"<서류 파일: {d.name}" + (" (사진을 글자로 읽은 것)" if d.kind == "photo" else "") + ">"
    return "\n\n".join(f"{head(d)}\n{d.text.strip()}" for d in docs)


def snapshot(docs: list[FamilyDoc]) -> dict[str, float]:
    return {d.name: d.mtime for d in docs}
