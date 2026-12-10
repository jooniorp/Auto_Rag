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
from .qwen import QwenClient, _unwrap, as_object
from .settings import Settings, mail_source_id, news_source_ids

_GREETING = re.compile(r"^(안녕|ㅎㅇ|고마워|고맙|감사|땡큐|thanks|hi|hello)", re.I)
TOP_AFTER_RERANK = 7
LOW_SCORE = 0.6  # 평가 dev: 답 있는 문항 최저 0.68, 답 없는 문항 0.58~0.74 → 점수로는 잘 안 갈려 아주 낮을 때만 경고
ANSWER_KEYS = ("summary", "programs")
RETRY_NUDGE = ("\n\n[형식] 위 JSON 예시처럼 summary·programs·quotes 등 모든 키를 가진 JSON 객체 하나로만 답하세요. "
               "인용 목록만 따로 보내거나 JSON을 문자열로 감싸지 마세요.")
ANSWER_MAX_TOKENS = 5000  # 제도가 여러 개면 JSON이 3천 토큰을 넘어 잘림(평가 53문항 중 6건)


@dataclass
class Event:
    kind: str  # step | extract | materials | answer_delta | answer | community | done | error
    name: str = ""
    data: dict = field(default_factory=dict)


NL = "\n"


_WORD = re.compile(r"[가-힣]{2,}")
_NEWS_STOP = {"서비스", "지원", "어르신", "노인", "대상", "신청", "기준", "가구", "단독", "수급", "자격", "여부",
              "금액", "방법", "절차", "받을", "있는", "관련", "사업", "제도", "혜택", "복지", "연계"}


def _collect_parts(data, parts: dict) -> None:
    """모델 응답에서 답 조각을 모은다: 온전한 답(full), 제도(programs), 인용(quotes)."""
    data = _unwrap(data)
    if isinstance(data, list):
        for x in data:
            _collect_parts(x, parts)
    elif isinstance(data, dict):
        if any(k in data for k in ANSWER_KEYS):
            if data.get("summary") or data.get("programs"):
                parts.setdefault("full", data)
            for k in ("programs", "quotes"):  # 온전한 답이 비어 있어도 조각은 챙김
                if isinstance(data.get(k), list):
                    parts.setdefault(k, []).extend(x for x in data[k] if isinstance(x, dict))
        elif "eligibility" in data and "name" in data:
            parts.setdefault("programs", []).append(data)
        elif "source" in data and "text" in data:
            parts.setdefault("quotes", []).append(data)


def _assemble(parts: dict) -> dict:
    if "full" in parts:
        full = parts["full"]
        if not full.get("quotes") and parts.get("quotes"):
            full["quotes"] = parts["quotes"]
        return full
    progs = parts.get("programs") or []
    if not progs:
        return {}
    seen, uniq = set(), []
    for p in progs:
        if p.get("name") not in seen:
            seen.add(p.get("name"))
            uniq.append(p)
    return {"summary": " ".join(p.get("reason", "") for p in uniq[:2]).strip(), "can_answer": True,
            "programs": uniq, "quotes": parts.get("quotes") or [], "caution": [], "need_info": []}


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
            # 질문과 핵심어가 하나도 안 겹치는 공지는 숨김(예: 퇴원 질문에 "품질인증" 보도자료)
            keys = {w for w in _WORD.findall(ext.get("search_query") or "") if w not in _NEWS_STOP}
            news["items"] = [n for n in news["items"] if any(k in n["title"] for k in keys)]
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
            "items": [{"no": i + 1, "file": m.file, "source": m.source_line, "kind": m.kind, "region": m.region,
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
            self.s.model_answer, "answer", max_tokens=ANSWER_MAX_TOKENS,
        ):
            buf += piece
            yield Event("answer_delta", "답변 작성", {"text": buf})
        timings["answer"] = time.time() - t
        # 모델이 가끔 답 객체 대신 인용 목록만, 제도 목록만 [ ]로 보내거나 JSON 문자열로 감싸 보낸다(12-10 확인).
        # 조각을 모아 두고, 온전한 답이 없으면 온도를 조금 올려 최대 2번 다시 받는다.
        parts: dict = {}
        try:
            _collect_parts(json.loads(buf), parts)
        except json.JSONDecodeError:
            pass
        for attempt in range(2):
            if "full" in parts:
                break
            try:
                _collect_parts(self.qwen.chat_json(
                    [{"role": "system", "content": prompts.ANSWER_SYSTEM}, {"role": "user", "content": user + RETRY_NUDGE}],
                    self.s.model_answer, f"answer_retry{attempt + 1}", max_tokens=ANSWER_MAX_TOKENS,
                    temperature=0.3, raw=True,
                ), parts)
            except (json.JSONDecodeError, ValueError):
                pass
        ans = _assemble(parts)
        if True:
            if not (ans.get("summary") or ans.get("programs")):
                try:  # 원인 확인용: 모델이 실제로 보낸 글을 남김(키 등 비밀값 없음)
                    log = self.s.hk_root / "logs"
                    log.mkdir(parents=True, exist_ok=True)
                    (log / f"answer_fail_{int(time.time())}.txt").write_text(
                        f"Q: {q}\n--- stream ---\n{buf[:3000]}\n--- retry ---\n{json.dumps(ans, ensure_ascii=False)[:3000]}",
                        encoding="utf-8")
                except Exception:
                    pass
                ans = {"summary": "답을 정리하는 중에 문제가 생겼어요. 잠시 뒤 같은 질문을 다시 보내 주세요.",
                       "can_answer": False, "programs": [], "quotes": [], "caution": [], "need_info": []}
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
