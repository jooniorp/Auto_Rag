"""④ 출력 검증 (prompt_design.md §7): 정규화 후 인용 대조, 빈말 제거, 문의처 채우기."""
from __future__ import annotations

import html
import re
import unicodedata

DEFAULT_CONTACT = "주민센터 또는 보건복지상담센터(129)"
_EMPTY_CAUTION = re.compile(r"(별도|특별한)\s*주의\s*사항\s*(은|이)?\s*없|일치하므로|그대로 유효")


def normalize(text: str) -> str:
    t = re.sub(r"<[^>]+>", " ", text or "")
    t = html.unescape(t)
    t = re.sub(r"^\s*\|?\s*-{3,}.*$", " ", t, flags=re.M)
    t = re.sub(r"[|*#○☑※\\]", " ", t)
    t = re.sub(r"(?m)^\s*-\s+", " ", t)
    t = unicodedata.normalize("NFKC", t)
    t = re.sub(r"[\"'“”‘’「」『』]", "", t)
    return re.sub(r"\s+", " ", t).strip()


def quote_found(quote: str, body: str) -> bool:
    q, b = normalize(quote), normalize(body)
    if not q:
        return False
    if q in b:
        return True
    pieces = [q[i : i + 40] for i in range(0, len(q), 40)]
    hit = sum(1 for p in pieces if p in b)
    return hit / len(pieces) >= 0.8


def check(answer: dict, materials_text: dict[int, str]) -> dict:
    """answer를 고쳐서 돌려준다. 버린 인용은 answer['_dropped_quotes']에 남긴다."""
    kept, dropped = [], []
    for q in answer.get("quotes") or []:
        try:
            src = int(q.get("source"))
        except (TypeError, ValueError):
            dropped.append(q)
            continue
        if src in materials_text and quote_found(q.get("text", ""), materials_text[src]):
            kept.append(q)
        else:
            dropped.append(q)
    answer["quotes"] = kept
    answer["_dropped_quotes"] = dropped

    progs = []
    for p in answer.get("programs") or []:
        cites = []
        for c in p.get("citations") or []:  # 모델이 "1"처럼 문자열로 줄 때도 받아 준다
            try:
                c = int(str(c).strip().strip("[]"))
            except ValueError:
                continue
            if c in materials_text and c not in cites:
                cites.append(c)
        if not cites:
            continue
        p["citations"] = cites
        progs.append(p)
    answer["programs"] = progs

    answer["caution"] = [c for c in (answer.get("caution") or []) if c and not _EMPTY_CAUTION.search(c)]
    answer["need_info"] = [c for c in (answer.get("need_info") or []) if c]
    if not (answer.get("contact") or "").strip():
        answer["contact"] = DEFAULT_CONTACT
    return answer
