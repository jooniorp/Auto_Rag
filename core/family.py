"""부모님 서류함(가상 인물 폴더) 읽기."""
from __future__ import annotations

from dataclasses import dataclass
import re
from pathlib import Path
from typing import Callable

IMAGE_EXT = {".jpg", ".jpeg", ".png", ".webp"}
TEXT_EXT = {".md", ".txt"}

# 모두 가상 인물. 지역은 시·도 + 구로 적는다(부산 중구 같은 같은 이름 구를 걸러 내기 위해).
PERSONAS = {
    # 사용자가 정하는 것은 서류함 폴더와 "누구 것인지" 한 단어뿐.
    # 이름·나이·상황·지역은 서류에서 자동으로 뽑는다(core/profile.py). 카드 순서 = 이 순서.
    "persona_c_gangbuk": {"who": "할머니"},
    "persona_a_junggu": {"who": "어머니"},
    "persona_b_dobong": {"who": "아버지"},
}
AVATAR = {"할머니": "👵", "할아버지": "👴", "어머니": "👩‍🦳", "아버지": "👴"}


@dataclass
class FamilyDoc:
    name: str
    text: str
    mtime: float
    kind: str = "text"  # text | photo
    path: Path | None = None
    ocr_sec: float = 0.0

    @property
    def title(self) -> str:
        """화면에 보일 이름: 파일명 대신 서류의 첫 제목 줄(안내 문구·'가상' 표시는 뺌)."""
        for line in self.text.splitlines():
            t = line.strip()
            if not t or t.startswith((">", "※")) or "가상 문서" in t:
                continue
            t = re.sub(r"^[#\[\s]+|[\]\s]+$", "", t)
            t = re.sub(r"\s*[(·]\s*(자녀 작성\s*·\s*)?가상\s*\)?\s*$", "", t).strip()
            if t:
                return t[:30]
        return self.name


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
            try:
                text, sec = ocr(p)
            except Exception as e:  # 사진 하나를 못 읽어도 서류함 전체가 멈추지 않게
                text, sec = f"(사진을 아직 읽지 못했어요: {type(e).__name__}. 잠시 뒤 '서류함 다시 읽기'를 눌러 주세요)", 0.0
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
