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

from . import family, langfix, materials, profile, prompts, validate, vision
from .mcp_client import MCPClient
from .qwen import QwenClient, as_object
from .settings import Settings, mail_source_id, news_source_ids

_GREETING = re.compile(r"^(안녕|ㅎㅇ|고마워|고맙|감사|땡큐|thanks|hi|hello)", re.I)
TOP_AFTER_RERANK = 7
LOW_SCORE = 0.7


@dataclass
class Event:
    kind: str  # step | extract | materials | answer_delta | answer | community | done | error
    name: str = ""
    data: dict = field(default_factory=dict)


NL = "\n"


def _texts(node) -> list[str]:
    """grep 결과(중첩 dict/list)에서 "text" 값만 순서대로 모은다."""
    out: list[str] = []
    if isinstance(node, dict):
        for k, v in node.items():
            if k == "text" and isinstance(v, str):
                out.append(v.strip())
            else:
                out.extend(_texts(v))
    elif isinstance(node, list):
        for v in node:
            out.extend(_texts(v))
    return out


class Pipeline:
    def __init__(self, s: Settings, mcp: MCPClient, qwen: QwenClient, mail: MCPClient | None = None):
        self.s, self.mcp, self.qwen, self.mail = s, mcp, qwen, mail
        self.manifest = materials.load_manifest(s.manifest)
        self._bg = ThreadPoolExecutor(2)

    def mail_search(self, persona: str, query: str) -> dict:
        """AutoRAG 메일 연결(mailcrawl)에서 이 가족의 메일만 찾는다. 메일 1통 = 항목 1개."""
        if self.mail is None:
            return {"items": [], "sec": 0.0}
        t = time.time()
        try:
            hits = self.mail.search(query, top_k=8, datasource_ids=[mail_source_id(persona)])
        except Exception as e:  # 메일이 안 돼도 답은 계속
            return {"items": [], "sec": time.time() - t, "error": str(e)[:200]}
        mails: dict[str, dict] = {}
        for h in hits:
            md = h.get("metadata") or {}
            key = md.get("messageId") or h.get("source")
            m = mails.setdefault(key, {"subject": md.get("subject", ""), "from": md.get("from", ""),
                                       "date": (md.get("date") or "")[:10], "parts": [], "score": h.get("score")})
            text = (h.get("content") or "").strip()
            if text and text not in m["parts"]:
                m["parts"].append(text)
        items = [{"subject": m["subject"], "from": m["from"], "date": m["date"], "score": m["score"],
                  "text": "\n".join(m["parts"])} for m in mails.values()]
        return {"items": items[:3], "sec": time.time() - t}

    def news_search(self, region: str | None, query: str) -> dict:
        """기관 공지 RSS(AutoRAG rss 연결)에서 관련 최근 소식. 판정 근거로 쓰지 않고 화면에만 보여 준다."""
        if self.mail is None:
            return {"items": [], "sec": 0.0}
        t = time.time()
        try:
            hits = self.mail.search(query, top_k=6, datasource_ids=news_source_ids(region))
        except Exception as e:
            return {"items": [], "sec": time.time() - t, "error": str(e)[:200]}
        items, seen = [], set()
        for h in hits:
            if (h.get("score") or 0) < 0.3:
                continue
            body = (h.get("content") or "").strip()
            title = body.split(NL)[0].strip()
            if not title or title in seen:
                continue
            seen.add(title)
            md = h.get("metadata") or {}
            ts = md.get("publishedAt")
            date = dt.datetime.fromtimestamp(ts / 1000).strftime("%Y-%m-%d") if ts else ""
            agency = "도봉구청" if "news_dobong" in (h.get("source") or "") else "보건복지부"
            items.append({"title": title, "date": date, "agency": agency, "score": h.get("score")})
        return {"items": items[:3], "sec": time.time() - t}

    def run(self, question: str, persona: str, today: str | None = None) -> Iterator[Event]:
        today = today or dt.date.today().isoformat()
        t0 = time.time()
        timings: dict[str, float] = {}
        usage_from = len(self.qwen.usage_log)  # 이번 질문의 호출만 돌려주기 위해(앱 전체 누적 방지)
        persona_info = family.PERSONAS.get(persona, {})
        docs = family.list_docs(self.s.family_docs, persona, ocr=lambda p: vision.ocr_image(self.s, p))
        personal = family.docs_block(docs)
        photos = [{"name": d.name, "sec": d.ocr_sec} for d in docs if d.kind == "photo"]
        yield Event("step", "서류 확인", {"files": [d.name for d in docs], "photos": photos, "ocr_model": self.s.model_ocr})

        q = question.strip()
        if len(q) <= 15 and _GREETING.search(q):  # 인사에는 메일·RSS 검색도 하지 않음
            yield Event("done", "fixed", {"reply": prompts.FIXED_REPLIES["chitchat"], "intent": "chitchat"})
            return

        # 지역은 서류에서 자동으로 뽑은 값(가족 카드와 같은 값, 캐시) → 없으면 ① 질문 정리 값
        prof = profile.build(self.s, self.qwen, persona, lambda p: vision.ocr_image(self.s, p))
        mail_job = self._bg.submit(self.mail_search, persona, question) if self.mail else None
        news_job = self._bg.submit(self.news_search, prof.get("region"), question) if self.mail else None

        # 메일은 ① 질문 정리 전에 합친다: 새 메일 내용이 검색어(search_query)와 Agent 질문에도 들어가도록
        if mail_job is not None:
            mail = mail_job.result()
            timings["mail"] = mail["sec"]
            if mail["items"]:
                personal += "\n\n" + "\n\n".join(
                    f"<메일: {m['subject']} (보낸 곳 {m['from']}, {m['date']})>\n{m['text']}" for m in mail["items"])
            yield Event("step", "메일 검색", mail)

        # ① 질문 정리
        t = time.time()
        ext = self.qwen.chat_json(
            [{"role": "user", "content": prompts.EXTRACT.format(today=today, question=q, personal=personal)}],
            self.s.model_extract, "extract", max_tokens=800,
        )
        timings["extract"] = time.time() - t
        region = prof.get("region") or ext.get("region")
        ext["region_used"] = region
        yield Event("extract", "질문 정리", {"extract": ext, "model": self.s.model_extract, "sec": timings["extract"]})
        intent = ext.get("intent") or "welfare"
        if intent != "welfare":
            yield Event("done", "fixed", {"reply": prompts.FIXED_REPLIES.get(intent, prompts.FIXED_REPLIES["out_of_scope"]), "intent": intent})
            return

        if news_job is not None:
            news = news_job.result()
            timings["news"] = news["sec"]
            yield Event("step", "최근 공지", news)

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
                    hits = [t[:200] for t in _texts(g) if len(t) >= 5][:3]  # 따옴표가 든 줄도 그대로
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
            ans = {}
        if not (ans.get("summary") or ans.get("programs")):
            # 스트림이 비거나 깨져 돌아온 경우(12-10 현장에서 1번 확인) 한 번 더 받는다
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
                                     "usage": self.qwen.usage_log[usage_from:], "extract": ext})
