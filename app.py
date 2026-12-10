"""부모님 서류함 복지 사서 — Streamlit 화면.

흐름: 가족 선택 → 질문 → (빠른 1차 답) 카드 → (자동) AutoRAG Agent가 더 조사해 확인·수정
실행: python -m streamlit run app.py
"""
from __future__ import annotations

import datetime as dt
import json
import time

import streamlit as st

from core import family
from core.agent import AgentRun, build_query
from core.mcp_client import MCPClient
from core.pipeline import Pipeline
from core.qwen import QwenClient
from core.settings import get_settings, write_autorag_config

st.set_page_config(page_title="부모님 서류함 복지 사서", page_icon="📂", layout="wide")

EXAMPLES = {
    "persona_c_gangbuk": ["할머니가 올해 100세가 되셨는데 강북구에서 받을 수 있는 지원이 뭐예요?"],
    "persona_a_junggu": [
        "엄마가 어제 퇴원하셨는데 혼자 계세요. 받을 수 있는 돌봄 서비스가 있을까요?",
        "중구 어르신 교통비 지원은 엄마가 얼마 받을 수 있어요?",
    ],
    "persona_b_dobong": ["아버지도 노인맞춤돌봄서비스를 받을 수 있나요?"],
}
BADGE = {"조건 충족 시 가능": ("🟢", "green"), "불가": ("🔴", "red"), "추가 정보 필요": ("🟡", "orange")}
REV_LABEL = {"confirm": ("✓ 확인됨", "green"), "replace": ("✎ 수정됨", "orange"), "add": ("＋ 보강됨", "blue"), "retract": ("✕ 철회", "red")}


@st.cache_resource(show_spinner="AutoRAG 검색 서버를 준비하는 중…")
def engine():
    s = get_settings()
    cfg = write_autorag_config(s)
    mcp = MCPClient(s, cfg)
    return s, cfg, Pipeline(s, mcp, QwenClient(s))


def today() -> str:
    return dt.date.today().isoformat()


# ---------------- 사이드바: 가족 서류함 ----------------
s, cfg, pipe = engine()
with st.sidebar:
    st.markdown("### 📂 부모님 서류함")
    persona = st.radio(
        "가족 선택", list(family.PERSONAS), format_func=lambda k: family.PERSONAS[k]["label"], key="persona"
    )
    docs = family.list_docs(s.family_docs, persona)
    seen = st.session_state.setdefault("seen_files", {})
    if persona not in seen:
        seen[persona] = family.snapshot(docs)
    new_files = [d.name for d in docs if d.name not in seen[persona]]
    for d in docs:
        with st.expander(("🆕 " if d.name in new_files else "📄 ") + d.name):
            st.caption("가상 서류")
            st.markdown(d.text)
    if new_files:
        st.success(f"새 서류 도착: {', '.join(new_files)}")
        if st.button("새 서류 반영하기"):
            seen[persona] = family.snapshot(docs)
            st.session_state["pending_q"] = "새로 온 서류와 관련해 챙길 것이 있나요?"
            st.rerun()
    st.button("🔄 서류함 다시 읽기")
    st.divider()
    st.caption(f"모델 · 질문 정리 `{s.model_extract}` · 답변 `{s.model_answer}` · 재정렬 `{s.model_rerank}` · Agent `{s.model_agent}`")
    st.caption("검색 · AutoRAG (MCP, dense+sparse+BM25)")

# ---------------- 본문 ----------------
st.markdown("## 부모님 서류함 복지 사서")
st.caption("부모님 서류를 먼저 읽고, 공식 문서 원문을 근거로 받을 수 있는 복지를 찾아 드려요. 빠르게 1차 답을 드린 뒤 AutoRAG Agent가 근거를 더 찾아 확인·수정해요.")

cols = st.columns(len(EXAMPLES[persona]) + 1)
clicked = None
for i, ex in enumerate(EXAMPLES[persona]):
    if cols[i].button(ex, key=f"ex_{persona}_{i}", use_container_width=True):
        clicked = ex
typed = st.chat_input("부모님에 대해 궁금한 복지를 물어보세요")
question = typed or clicked or st.session_state.pop("pending_q", None)


def render_answer(res: dict) -> None:
    ans = res.get("answer")
    if res.get("fixed"):
        st.info(res["fixed"])
        return
    if not ans:
        return
    st.markdown(f"#### 💬 {ans.get('summary', '')}")
    meta = []
    if ans.get("as_of"):
        meta.append(f"기준: {ans['as_of']}")
    if res.get("top_low"):
        meta.append("⚠️ 관련 자료가 부족할 수 있어요")
    if meta:
        st.caption(" · ".join(meta))
    mats = {m["no"]: m for m in res.get("materials", [])}
    for p in ans.get("programs", []):
        icon, color = BADGE.get(p.get("eligibility"), ("⚪", "gray"))
        with st.container(border=True):
            c1, c2 = st.columns([3, 2])
            c1.markdown(f"**{icon} {p.get('name', '')}**")
            c2.markdown(f":{color}-badge[{p.get('eligibility', '')}] :gray-badge[{p.get('region', '')}]")
            if p.get("reason"):
                st.markdown(f"**왜?** {p['reason']}")
            if p.get("benefit"):
                st.markdown(f"**지원 내용** {p['benefit']}")
            if p.get("conditions"):
                st.markdown("**조건** " + " / ".join(p["conditions"]))
            card = p.get("apply_card") or {}
            if any(card.get(k) for k in ("where", "contact", "documents", "deadline")):
                with st.expander("🗂 신청 준비 카드"):
                    if card.get("where"):
                        st.markdown(f"- **어디에** {card['where']}")
                    if card.get("contact"):
                        st.markdown(f"- **문의** {card['contact']}")
                    if card.get("documents"):
                        st.markdown("- **가져갈 서류** " + ", ".join(card["documents"]))
                    if card.get("deadline"):
                        st.markdown(f"- **기한** {card['deadline']}")
            srcs = [mats[c]["source"] for c in p.get("citations", []) if c in mats]
            st.caption("근거: " + " | ".join(f"[{c}] {mats[c]['source'][:70]}" for c in p.get("citations", []) if c in mats))
    for c in ans.get("caution", []):
        st.warning(c)
    for n in ans.get("need_info", []):
        st.info("❓ " + n)
    st.markdown(f"**문의처** {ans.get('contact', '')}")
    with st.expander("📜 원문 보기 (인용 대조 통과한 문장)"):
        for qt in ans.get("quotes", []):
            m = mats.get(qt.get("source"))
            st.markdown(f"> {qt.get('text', '')}")
            if m:
                st.caption(f"[자료 {m['no']}] {m['source']}")
        st.divider()
        for m in res.get("materials", []):
            st.markdown(f"**[자료 {m['no']}]** {m['source']}" + (f" · 재정렬 점수 {m['score']:.2f}" if m.get("score") else ""))
    comm = res.get("community") or {}
    if comm.get("items") or comm.get("institutions"):
        with st.expander("🏠 추가로 도움받을 곳 (지역 기관 · 판정 근거 아님)"):
            for it in comm.get("items", []):
                st.markdown(f"**{it['title']}**")
                st.caption(it["source"])
            if comm.get("institutions"):
                st.dataframe(
                    [{k: r[k] for k in ("name", "kind", "dong_scope", "phone", "address", "as_of", "caution")} for r in comm["institutions"]],
                    hide_index=True, use_container_width=True,
                )
    with st.expander("🔍 Qwen에 보낸 내용과 단계별 시간"):
        st.json(res.get("extract", {}))
        st.json(res.get("timings", {}))


def run_pipeline(q: str) -> dict:
    res = {"question": q, "persona": persona, "materials": []}
    with st.status("빠른 1차 답을 만드는 중…", expanded=True) as status:
        live = st.empty()
        for ev in pipe.run(q, persona, today()):
            if ev.kind == "step" and ev.name == "서류 확인":
                st.write(f"✅ 부모님 서류 확인 — {', '.join(ev.data['files'])}")
            elif ev.kind == "extract":
                st.write(f"✅ Qwen API 호출 `{ev.data['model']}` — 질문 정리 ({ev.data['sec']:.1f}초)")
                res["extract"] = ev.data["extract"]
            elif ev.kind == "step" and ev.name == "문서 검색":
                st.write(f"✅ AutoRAG 검색(MCP) — 자료 {ev.data['found']}건 ({ev.data['sec']:.1f}초)")
                if ev.data["removed_region"]:
                    st.write(f"🧭 다른 지역 자료 {len(ev.data['removed_region'])}건 제외 (시·도+구 비교)")
            elif ev.kind == "materials":
                st.write(f"✅ Qwen `qwen3-rerank` 재정렬 — 근거 {len(ev.data['items'])}개 ({ev.data['sec']:.1f}초)")
                res["materials"] = ev.data["items"]
                res["top_low"] = ev.data["low"]
            elif ev.kind == "community":
                res["community"] = ev.data
            elif ev.kind == "answer_delta":
                live.caption("✍️ 답변 작성 중… " + ev.data["text"][-120:].replace("\n", " "))
            elif ev.kind == "answer":
                live.empty()
                st.write(f"✅ Qwen API 호출 `{ev.data['model']}` — 답변 작성 ({ev.data['sec']:.1f}초)")
                res["answer"] = ev.data["answer"]
            elif ev.kind == "done":
                if ev.name == "fixed":
                    res["fixed"] = ev.data["reply"]
                else:
                    res["timings"] = ev.data["timings"]
                    res["extract"] = ev.data.get("extract", res.get("extract"))
        total = (res.get("timings") or {}).get("total")
        status.update(label=f"1차 답 완료" + (f" ({total:.0f}초)" if total else ""), state="complete", expanded=False)
    path = s.runs_dir / f"app_{int(time.time())}.json"
    path.write_text(json.dumps(res, ensure_ascii=False, indent=2), encoding="utf-8")
    return res


if question:
    old = st.session_state.get("agent")
    if old:
        old["run"].stop()
    st.session_state["agent"] = None
    st.session_state["result"] = None
    with st.chat_message("user"):
        st.markdown(question)
    with st.chat_message("assistant"):
        res = run_pipeline(question)
    st.session_state["result"] = res
    if res.get("answer") and not res.get("fixed"):
        who = family.PERSONAS[persona]["who"]
        st.session_state["agent"] = {
            "run": AgentRun(s, cfg, build_query(question, res.get("extract", {}), who)),
            "events": [], "done": False, "started": time.time(),
        }
    st.rerun()

res = st.session_state.get("result")
if res and res.get("persona") == persona:
    with st.chat_message("user"):
        st.markdown(res["question"])
    with st.chat_message("assistant"):
        render_answer(res)


@st.fragment(run_every=2)
def agent_panel() -> None:
    ag = st.session_state.get("agent")
    if not ag:
        return
    run: AgentRun = ag["run"]
    while not ag["done"]:
        try:
            o = run.q.get_nowait()
        except Exception:
            break
        if o is None:
            ag["done"] = True
            break
        ag["events"].append(run._to_event(o))
    evs = ag["events"]
    prelim = next((e for e in evs if e.kind == "preliminary"), None)
    final = next((e for e in reversed(evs) if e.kind == "final"), None)
    revs = [e for e in evs if e.kind == "revision"]
    errs = [e for e in evs if e.kind == "error"]
    progress = [e.data.get("text") for e in evs if e.kind == "progress" and e.data.get("text")]
    st.markdown("### 🔎 AutoRAG Agent 검증")
    if not ag["done"] and not final:
        st.caption(f"AutoRAG Agent(`{s.model_agent}`)가 근거를 더 찾아 1차 답을 확인하는 중… {time.time() - ag['started']:.0f}초"
                   + (f" · {progress[-1][:60]}" if progress else ""))
    if prelim:
        with st.expander(f"Agent 빠른 1차 확인 ({prelim.sec:.0f}초)", expanded=not final):
            st.markdown(prelim.data["answer"])
    for r in revs:
        label, color = REV_LABEL.get(r.data.get("op"), (r.data.get("op", ""), "gray"))
        with st.container(border=True):
            st.markdown(f":{color}-badge[{label}] ({r.sec:.0f}초) {r.data.get('reason', '')}")
            if r.data.get("original"):
                st.caption(f"전: {r.data['original']}")
            if r.data.get("text") or r.data.get("replacement"):
                st.markdown(f"후: {r.data.get('text') or r.data.get('replacement')}")
    if final:
        st.success(f"Agent 검증 완료 ({final.sec:.0f}초) — 수정 {len([r for r in revs if r.data.get('op') != 'confirm'])}건")
        with st.expander("Agent 최종 답 보기"):
            st.markdown(final.data["answer"])
            for it in final.data.get("results", [])[:5]:
                st.caption(f"📄 {it.get('source') or it.get('path') or it}")
    for e in errs:
        st.error(f"Agent 오류: {e.data.get('message')}")


agent_panel()

st.divider()
st.caption("공식 문서를 바탕으로 한 안내예요. 최종 지원 여부는 주민센터 등 담당 기관에서 결정해요. · 보건복지부 자료는 공공누리 조건에 따라 출처를 표시해요. · 서류함의 인물과 서류는 모두 가상이에요.")
