"""기본 흐름: 인사 거르기 → ① 질문 정리 → 검색×2 → 자료 정리 → 지역 필터 → 리랭크 → (시점이면 grep) → ④ 답변 → 검증.

화면이 단계별로 보여 줄 수 있게 이벤트를 차례로 내보낸다(generator).
"""
from __future__ import annotations

import datetime as dt
import json
import re
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from typing import Iterator

from . import family, langfix, materials, prompts, validate, vision
from .mcp_client import MCPClient
from .qwen import QwenClient, as_object
from .settings import Settings

_GREETING = re.compile(r"^(안녕|ㅎㅇ|고마워|고맙|감사|땡큐|thanks|hi|hello)", re.I)
TOP_AFTER_RERANK = 7
LOW_SCORE = 0.7


@dataclass
class Event:
    kind: str  # step | extract | materials | answer_delta | answer | community | done | error
    name: str = ""
    data: dict = field(default_factory=dict)


class Pipeline:
    def __init__(self, s: Settings, mcp: MCPClient, qwen: QwenClient):
        self.s, self.mcp, self.qwen = s, mcp, qwen
        self.manifest = materials.load_manifest(s.manifest)

    def run(self, question: str, persona: str, today: str | None = None) -> Iterator[Event]:
        today = today or dt.date.today().isoformat()
        t0 = time.time()
        timings: dict[str, float] = {}
        persona_info = family.PERSONAS.get(persona, {})
        docs = family.list_docs(self.s.family_docs, persona, ocr=lambda p: vision.ocr_image(self.s, p))
        personal = family.docs_block(docs)
        photos = [{"name": d.name, "sec": d.ocr_sec} for d in docs if d.kind == "photo"]
        yield Event("step", "서류 확인", {"files": [d.name for d in docs], "photos": photos, "ocr_model": self.s.model_ocr})

        q = question.strip()
        if len(q) <= 15 and _GREETING.search(q):
            yield Event("done", "fixed", {"reply": prompts.FIXED_REPLIES["chitchat"], "intent": "chitchat"})
            return

        # ① 질문 정리
        t = time.time()
        ext = self.qwen.chat_json(
            [{"role": "user", "content": prompts.EXTRACT.format(today=today, question=q, personal=personal)}],
            self.s.model_extract, "extract", max_tokens=800,
        )
        timings["extract"] = time.time() - t
        region = persona_info.get("region") or ext.get("region")
        ext["region_used"] = region
        yield Event("extract", "질문 정리", {"extract": ext, "model": self.s.model_extract, "sec": timings["extract"]})
        intent = ext.get("intent") or "welfare"
        if intent != "welfare":
            yield Event("done", "fixed", {"reply": prompts.FIXED_REPLIES.get(intent, prompts.FIXED_REPLIES["out_of_scope"]), "intent": intent})
            return

        # ② 검색: 원래 질문 + 보강 검색어를 동시에
        t = time.time()
        queries = [q]
        sq = (ext.get("search_query") or "").strip()
        if sq and sq != q:
            queries.append(sq)
        with ThreadPoolExecutor(len(queries)) as ex:
            results_list = list(ex.map(lambda x: self.mcp.search(x, 20), queries))
        merged = [r for rs in results_list for r in rs]
        timings["search"] = time.time() - t
        all_mats = materials.build(merged, self.manifest)
        kept = [m for m in all_mats if materials.region_ok(m, region)]
        removed = [m for m in all_mats if m not in kept]
        community = [m for m in kept if m.kind == "community"]
        pool = [m for m in kept if m.kind != "community"]
        yield Event("step", "문서 검색", {
            "sec": timings["search"], "queries": queries, "found": len(all_mats),
            "removed_region": [f"{m.title} ({m.region})" for m in removed],
        })

        # ③ 리랭크(보강 검색어 기준) + 리랭크 전 상위 3개
        t = time.time()
        top_score = None
        if pool:
            order = self.qwen.rerank(sq or q, [m.text[:2000] for m in pool], top_n=min(TOP_AFTER_RERANK, len(pool)))
            chosen = []
            for idx, score in order:
                pool[idx].rerank_score = score
                chosen.append(pool[idx])
            top_score = order[0][1] if order else None
            for m in pool[:3]:
                if m not in chosen:
                    chosen.append(m)
        else:
            chosen = []
        timings["rerank"] = time.time() - t

        # 시점 질문: 상위 공식 문서 안에서 정확 검색
        if ext.get("time_question"):
            for m in [c for c in chosen if c.kind == "official"][:3]:
                try:
                    g = self.mcp.grep(r"적용시점|시행일|부터 시행|기준연도", glob=f"*{m.file}*")
                    lines = json.dumps(g, ensure_ascii=False)
                    hits = re.findall(r'"text":\s*"([^"]{5,200})"', lines)[:3]
                    if hits:
                        m.text += "\n[정확 검색] " + " / ".join(hits)
                except Exception:
                    pass

        yield Event("materials", "근거 정리", {
            "sec": timings["rerank"], "top_score": top_score, "low": top_score is not None and top_score < LOW_SCORE,
            "items": [{"no": i + 1, "source": m.source_line, "kind": m.kind, "region": m.region,
                       "score": m.rerank_score, "text": m.text, "url": m.url, "license": m.license} for i, m in enumerate(chosen)],
        })
        if community:
            yield Event("community", "추가로 도움받을 곳", {
                "items": [{"title": m.title, "source": m.source_line, "text": m.text} for m in community[:2]],
                "institutions": materials.load_institutions(self.s.institutions, region),
            })
        else:
            yield Event("community", "추가로 도움받을 곳", {
                "items": [], "institutions": materials.load_institutions(self.s.institutions, region),
            })

        # ④ 답변(스트리밍)
        mat_block = "\n\n".join(f"[자료 {i + 1}] 출처: {m.source_line}\n{m.text[:3500]}" for i, m in enumerate(chosen))
        if not mat_block:
            mat_block = "[자료 없음] 이 지역·주제에 맞는 자료를 찾지 못했습니다."
        user = prompts.ANSWER_USER.format(
            materials=mat_block, personal=personal, today=today, question=q, who=persona_info.get("who", "부모님"),
            extract=json.dumps({k: v for k, v in ext.items() if k != "region_used"}, ensure_ascii=False),
        )
        t = time.time()
        buf = ""
        for piece in self.qwen.chat_json_stream(
            [{"role": "system", "content": prompts.ANSWER_SYSTEM}, {"role": "user", "content": user}],
            self.s.model_answer, "answer",
        ):
            buf += piece
            yield Event("answer_delta", "답변 작성", {"text": buf})
        timings["answer"] = time.time() - t
        try:
            ans = as_object(json.loads(buf))
        except json.JSONDecodeError:
            ans = self.qwen.chat_json(
                [{"role": "system", "content": prompts.ANSWER_SYSTEM}, {"role": "user", "content": user}],
                self.s.model_answer, "answer_retry",
            )
        ans = validate.check(ans, {i + 1: m.text for i, m in enumerate(chosen)})
        t = time.time()
        fixed_n = langfix.fix(ans, self.qwen, self.s.model_answer)
        if fixed_n:
            timings["langfix"] = time.time() - t
            ans["_langfix"] = fixed_n
        timings["total"] = time.time() - t0
        yield Event("answer", "답변", {"answer": ans, "model": self.s.model_answer, "sec": timings["answer"]})
        yield Event("done", "done", {"timings": {k: round(v, 2) for k, v in timings.items()},
                                     "usage": list(self.qwen.usage_log), "extract": ext})
