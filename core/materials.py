"""검색 결과 → 자료 단위 정리, 출처 줄, 지역 필터 (prompt_design.md §6.1, §7.2, §7.3)."""
from __future__ import annotations

import csv
import re
from dataclasses import dataclass, field
from pathlib import Path

NATIONWIDE = "전국"


@dataclass
class Material:
    key: str
    file: str
    kind: str  # official | datagokr | community
    region: str
    title: str
    source_line: str
    text: str
    pages: list[int] = field(default_factory=list)
    first_rank: int = 0
    rerank_score: float | None = None
    url: str = ""
    license: str = ""  # 화면 표시용(모델에는 보내지 않음)


def load_manifest(path: Path) -> dict[str, dict]:
    with path.open(encoding="utf-8-sig") as f:
        return {row["file"]: row for row in csv.DictReader(f)}


def _md_header(text: str) -> dict:
    head = {"title": "", "region": NATIONWIDE}
    for line in text.splitlines()[:15]:
        if line.startswith("# ") and not head["title"]:
            head["title"] = line[2:].strip()
        m = re.match(r"-\s*구분:\s*(.+)", line)
        if m:
            part = m.group(1).split("·")[-1].strip()
            head["region"] = part if part else NATIONWIDE
        for key in ("정보 최종 수정일", "정보 확인일", "서비스 ID", "출처"):
            m = re.match(rf"-\s*{key}:\s*(.+)", line)
            if m:
                head[key] = m.group(1).strip()
    return head


def build(results: list[dict], manifest: dict[str, dict]) -> list[Material]:
    """검색 결과(여러 검색 합친 것, 순서 유지) → 자료 목록.

    공공데이터포털·지역 기관 문서는 문서 전체를 1개로, 공식 문서는 같은 쪽 조각을 이어 붙인다.
    """
    mats: dict[str, Material] = {}
    seen_chunks: set[str] = set()
    for rank, r in enumerate(results):
        src = Path(r["source"])
        fname = src.name
        md = r.get("metadata", {})
        cid = md.get("minsyncChunkId") or f"{fname}:{md.get('lineNumber')}"
        if cid in seen_chunks:
            continue
        seen_chunks.add(cid)
        if fname.startswith(("datagokr_", "community_")):
            if fname in mats:
                continue
            try:
                full = src.read_text(encoding="utf-8")
            except OSError:
                full = r.get("content", "")
            h = _md_header(full)
            kind = "community" if fname.startswith("community_") else "datagokr"
            if kind == "datagokr":
                line = f"{h['title']} · 공공데이터포털(한국사회보장정보원) · 정보 수정일 {h.get('정보 최종 수정일', '미확인')}"
            else:
                line = f"{h['title']} · 지역 기관 자료(판정 근거 아님) · 정보 확인일 {h.get('정보 확인일', '미확인')}"
            mats[fname] = Material(fname, fname, kind, h["region"], h["title"], line, full, [], rank)
        else:
            page = md.get("pageStart")
            key = f"{fname}#p{page}"
            content = (r.get("content") or "").strip()
            if key in mats:
                m = mats[key]
                if content and content not in m.text:
                    m.text += "\n" + content
                continue
            info = manifest.get(fname, {})
            title = info.get("title_ko") or fname
            parts = [title]
            if page:
                parts.append(f"{page}쪽")
            if md.get("section"):
                parts.append(str(md["section"])[:40])
            if info.get("doc_role"):
                parts.append(f"문서 유형: {info['doc_role']}")
            if info.get("institution"):
                parts.append(f"기관: {info['institution']}")
            kogl = (info.get("kogl_type") or "").strip()
            license_ = f"공공누리 제{kogl}유형" if kogl.isdigit() else "공공누리 유형 확인 중"
            mats[key] = Material(
                key, fname, "official", NATIONWIDE, title, " · ".join(parts), content,
                [page] if page else [], rank, url=info.get("source_url", ""), license=license_,
            )
    return sorted(mats.values(), key=lambda m: m.first_rank)


def region_ok(m: Material, region: str | None) -> bool:
    """시·도 + 구를 함께 비교한다(구 이름만 비교하면 부산 중구가 서울 중구에 섞임)."""
    if m.region in (NATIONWIDE, ""):
        return True
    if not region:
        return m.kind != "community"
    if m.region == region:
        return True
    city = region.split()[0]
    return m.region == city  # 서울특별시 전체 사업


def load_institutions(path: Path, region: str | None) -> list[dict]:
    if not region or not path.exists():
        return []
    with path.open(encoding="utf-8-sig") as f:
        return [row for row in csv.DictReader(f) if row["region"] == region]
