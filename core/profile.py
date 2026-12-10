"""가족 카드 자동 만들기: 서류함 안의 서류를 Qwen이 읽어 이름·나이·지금 상황·지역을 뽑는다.

사용자가 정하는 것은 서류함이 누구 것인지(할머니/어머니/아버지) 한 단어뿐이다.
결과는 서류 목록(이름·크기·수정 시각)이 같으면 다시 부르지 않도록 hk/cache/profiles에 저장한다.
"""
from __future__ import annotations

import datetime as dt
import hashlib
import json
from pathlib import Path

from . import family
from .qwen import QwenClient
from .settings import Settings

PROMPT = """다음은 한 어르신에 관한 가상 서류들입니다. 서류를 정리한 사람은 이 어르신의 손주 또는 자녀이고,
서류의 주인공은 그 사람의 "{who}"입니다. 서류에 다른 가족 이야기가 섞여 있어도 "{who}"에 대해서만 답하세요.
오늘은 {today}입니다.

가족 카드에 넣을 정보를 JSON 하나로만 답하세요.
- name: 주인공 이름(서류에 적힌 그대로, "(가상)" 표시는 빼고)
- age: 오늘 기준 만 나이 숫자(생년이 있으면 계산, 없으면 서류에 적힌 나이, 모르면 null)
- situation: 지금 가장 중요한 상황 하나, 공백 포함 12자 이내, 쉬운 말로(예: "퇴원 후 혼자 지내심", "장기요양 3등급"). 쉼표로 여러 개 나열하지 말 것
- region: 사는 곳 "시·도 + 구"(예: "서울특별시 중구"), 모르면 null
서류에 없는 내용은 지어내지 말고 null로 두세요.

[서류]
{docs}"""


def _key(s: Settings, persona: str) -> str:
    parts = []
    for p in sorted((s.family_docs / persona).glob("*")):
        if p.is_file() and p.suffix.lower() in family.TEXT_EXT | family.IMAGE_EXT:
            st = p.stat()
            parts.append(f"{p.name}|{st.st_size}|{st.st_mtime_ns}")
    return hashlib.sha1("\n".join(parts).encode()).hexdigest()[:16]


def _cache(s: Settings, persona: str) -> Path:
    d = s.hk_root / "cache" / "profiles"
    d.mkdir(parents=True, exist_ok=True)
    return d / f"{persona}_{_key(s, persona)}.json"


def is_fresh(s: Settings, persona: str) -> bool:
    return _cache(s, persona).exists()


def build(s: Settings, qwen: QwenClient, persona: str, ocr) -> dict:
    """{"name","age","situation","region","auto": True}. 실패하면 빈 값과 error."""
    if persona not in family.PERSONAS:  # 서류함 없이 묻는 경우(평가셋 일반 질문 등)
        return {}
    path = _cache(s, persona)
    if path.exists():
        return json.loads(path.read_text(encoding="utf-8"))
    who = family.PERSONAS[persona]["who"]
    docs = family.list_docs(s.family_docs, persona, ocr=ocr)
    try:
        out = qwen.chat_json(
            [{"role": "user", "content": PROMPT.format(who=who, today=dt.date.today().isoformat(),
                                                       docs=family.docs_block(docs)[:12000])}],
            s.model_extract, "profile", max_tokens=200,
        )
    except Exception as e:
        return {"name": None, "age": None, "situation": None, "region": None, "error": str(e)[:200]}
    prof = {k: out.get(k) for k in ("name", "age", "situation", "region")}
    prof["auto"] = True
    path.write_text(json.dumps(prof, ensure_ascii=False), encoding="utf-8")
    return prof
