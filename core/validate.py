"""④ 출력 검증 (prompt_design.md §7): 정규화 후 인용 대조, 빈말 제거, 문의처 채우기."""
from __future__ import annotations

import html
import re
import unicodedata

DEFAULT_CONTACT = "주민센터 또는 보건복지상담센터(129)"
_EMPTY_CAUTION = re.compile(r"(별도|특별한)\s*주의\s*사항\s*(은|이)?\s*없|일치하므로|그대로 유효")


def _as_str(v) -> str:
    """모델이 문자열 자리에 {"기관": .., "전화": ..}나 목록을 줄 때도 글로 바꾼다(평가 p05에서 확인)."""
    if v is None:
        return ""
    if isinstance(v, dict):
        return " · ".join(_as_str(x) for x in v.values() if x)
    if isinstance(v, list):
        return ", ".join(_as_str(x) for x in v if x)
    return str(v)


def _str_list(v) -> list[str]:
    if v is None:
        return []
    return [_as_str(x) for x in (v if isinstance(v, list) else [v])]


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
        if not isinstance(q, dict):
            dropped.append(q)
            continue
        q["text"] = _as_str(q.get("text"))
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
        if not isinstance(p, dict):
            continue
        for k in ("name", "region", "eligibility", "reason", "benefit", "how_to_apply"):
            if k in p:
                p[k] = _as_str(p[k])
        p["conditions"] = [c for c in _str_list(p.get("conditions")) if c]
        card = p.get("apply_card") if isinstance(p.get("apply_card"), dict) else {}
        for k in ("where", "contact", "deadline"):
            if k in card:
                card[k] = _as_str(card[k])
        card["documents"] = [d for d in _str_list(card.get("documents")) if d]
        p["apply_card"] = card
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

    answer["caution"] = [c for c in _str_list(answer.get("caution")) if c and not _EMPTY_CAUTION.search(c)]
    answer["need_info"] = [c for c in _str_list(answer.get("need_info")) if c]
    answer["contact"] = _as_str(answer.get("contact"))
    if not answer["contact"].strip():
        answer["contact"] = DEFAULT_CONTACT
    return answer
