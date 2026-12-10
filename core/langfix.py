"""답변에 중국어(한자) 단어가 섞여 나올 때 한국어로 고친다(12-10 현장에서 '尽快', '记载' 확인).

원문 인용(quotes)은 공식 문서 글자 그대로여야 하므로 건드리지 않는다.
한자가 없으면 모델을 부르지 않는다.
"""
from __future__ import annotations

import json
import re

HAN = re.compile(r"[一-鿿㐀-䶿]")
SKIP_KEYS = {"quotes", "citations"}

PROMPT = """다음 JSON의 items는 한국어 안내 문장들입니다. 중간에 중국어(한자) 단어가 섞여 있습니다.
섞인 중국어 단어만 뜻이 같은 자연스러운 한국어로 바꾸고, 나머지 글자는 그대로 두세요.
items의 개수와 순서를 그대로 지켜 {{"items": [...]}} JSON으로만 답하세요.

{payload}"""


def _collect(node, path, out):
    if isinstance(node, dict):
        for k, v in node.items():
            if k not in SKIP_KEYS:
                _collect(v, path + [k], out)
    elif isinstance(node, list):
        for i, v in enumerate(node):
            _collect(v, path + [i], out)
    elif isinstance(node, str) and HAN.search(node):
        out.append((path, node))


def _set(root, path, value):
    for k in path[:-1]:
        root = root[k]
    root[path[-1]] = value


def fix(answer: dict, qwen, model: str) -> int:
    """고친 문장 수를 돌려준다. 실패하면 원래 답을 그대로 둔다."""
    found: list = []
    _collect(answer, [], found)
    if not found:
        return 0
    try:
        res = qwen.chat_json(
            [{"role": "user", "content": PROMPT.format(payload=json.dumps({"items": [t for _, t in found]}, ensure_ascii=False))}],
            model, "langfix", max_tokens=1500,
        )
        items = res.get("items")
        if not isinstance(items, list) or len(items) != len(found):
            return 0
        n = 0
        for (path, old), new in zip(found, items):
            if isinstance(new, str) and new.strip() and not HAN.search(new):
                _set(answer, path, new)
                n += 1
        return n
    except Exception:
        return 0
