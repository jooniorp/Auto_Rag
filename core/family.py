"""부모님 서류함(가상 인물 폴더) 읽기."""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

# 모두 가상 인물. 지역은 시·도 + 구로 적는다(부산 중구 같은 같은 이름 구를 걸러 내기 위해).
PERSONAS = {
    "persona_c_gangbuk": {"label": "강북구 할머니 최복례 (가상, 100세)", "region": "서울특별시 강북구", "who": "할머니"},
    "persona_a_junggu": {"label": "중구 어머니 이순옥 (가상, 77세)", "region": "서울특별시 중구", "who": "어머니"},
    "persona_b_dobong": {"label": "도봉구 부모님 박영철 (가상, 장기요양 3등급)", "region": "서울특별시 도봉구", "who": "부모님"},
}


@dataclass
class FamilyDoc:
    name: str
    text: str
    mtime: float


def list_docs(root: Path, persona: str) -> list[FamilyDoc]:
    folder = root / persona
    docs = []
    for p in sorted(folder.glob("*")):
        if p.is_file() and p.suffix.lower() in {".md", ".txt"}:
            docs.append(FamilyDoc(p.name, p.read_text(encoding="utf-8"), p.stat().st_mtime))
    return docs


def docs_block(docs: list[FamilyDoc]) -> str:
    return "\n\n".join(f"<서류 파일: {d.name}>\n{d.text.strip()}" for d in docs)


def snapshot(docs: list[FamilyDoc]) -> dict[str, float]:
    return {d.name: d.mtime for d in docs}
