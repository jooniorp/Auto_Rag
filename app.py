"""부모님 서류함 복지 사서 — Streamlit 화면.

흐름: 가족 선택 → 질문 → (빠른 1차 답) 카드 → (자동) AutoRAG Agent가 더 조사해 확인·수정
실행: python -m streamlit run app.py
"""
from __future__ import annotations

import datetime as dt
import html
import json
import re
import time
from concurrent.futures import ThreadPoolExecutor

import streamlit as st

from core import family, langfix, mailbox, profile, vision
from core.agent import AgentRun, build_query
from core.mcp_client import MCPClient
from core.pipeline import Pipeline
from core.qwen import QwenClient
from core.settings import get_settings, write_autorag_config, write_mail_config

st.set_page_config(page_title="부모님 서류함 복지 사서", page_icon="📂", layout="wide")

st.markdown(
    """
<style>
@import url('https://cdn.jsdelivr.net/gh/orioncactus/pretendard@v1.3.9/dist/web/variable/pretendardvariable.min.css');
@import url('https://fonts.googleapis.com/css2?family=Gowun+Batang:wght@400;700&display=swap');
html, body, .stApp, .stMarkdown, p, li, label, input, textarea { font-family: "Pretendard Variable", Pretendard, "Malgun Gothic", sans-serif; }
[data-testid="stIconMaterial"], .material-symbols-rounded { font-family: "Material Symbols Rounded" !important; }
.stMarkdown p, .stMarkdown li { font-size: 1.08rem; line-height: 1.7; }
h1, h2, h3, h4 { font-family: "Gowun Batang", "Batang", serif !important; color: #1F2A33; letter-spacing: -0.01em; }
.app-title { font-family: "Gowun Batang", serif; font-size: 2.3rem; font-weight: 700; color: #1F2A33; margin: 0 0 .25rem 0; }
.app-lede { font-size: 1.1rem; color: #4A5763; max-width: 46rem; margin-bottom: 1.2rem; }
[data-testid="stSidebar"] { background: #E7ECE6; border-right: 1px solid #CBD4CC; }
[data-testid="stSidebar"] [data-testid="stExpander"] details { background: #FFFFFF; border-left: 5px solid #D9C78F; border-radius: 2px 8px 8px 2px; }
.summary { font-family: "Gowun Batang", serif; font-size: 1.35rem; line-height: 1.65; color: #1F2A33; border-left: 4px solid #2D5D7B; padding: .2rem 0 .2rem 1rem; margin: .4rem 0 1rem 0; }
.prog-head { display: flex; justify-content: space-between; align-items: flex-start; gap: 1rem; }
.prog-name { font-family: "Gowun Batang", serif; font-size: 1.3rem; font-weight: 700; color: #1F2A33; }
.prog-region { font-size: .92rem; color: #5B6873; margin-top: .15rem; }
.stamp { flex: none; font-family: "Gowun Batang", serif; font-weight: 700; font-size: 1.05rem; padding: .35rem .8rem; border: 3px double currentColor; border-radius: 10px; transform: rotate(-6deg); opacity: .9; white-space: nowrap; }
.stamp-ok { color: #2E7D4F; } .stamp-no { color: #B3261E; } .stamp-need { color: #A3670A; }
.why { background: #FFFFFF; border: 1px solid #D5DDD6; border-radius: 6px; padding: .6rem .9rem; margin: .5rem 0; }
.rev-before { color: #7A848C; text-decoration: line-through; font-size: .98rem; }
.rev-after { background: #FFF3C4; padding: .1rem .3rem; border-radius: 3px; }
.foot { font-size: .9rem; color: #5B6873; }
@media (prefers-reduced-motion: reduce) { .stamp { transform: none; } }
[class*="st-key-ex_"] button { min-height: 3.2rem; padding: .5rem 1rem; text-align: left; }
[class*="st-key-ex_"] button * { white-space: normal !important; overflow: visible !important; text-overflow: clip !important; font-size: 1rem !important; line-height: 1.45 !important; }
.pick-title, .ask-title { font-family: "Gowun Batang", serif; font-size: 1.25rem; font-weight: 700; color: #1F2A33; margin: 1.1rem 0 .5rem 0; }
.fam-card { display: flex; gap: .9rem; align-items: center; background: #FFFFFF; border: 1px solid #D5DDD3; border-radius: 14px; padding: .9rem 1rem; min-height: 128px; }
.fam-card.fam-on { border: 2px solid #2D5D7B; background: #EEF3F6; }
.fam-avatar { flex: none; width: 64px; height: 64px; border-radius: 50%; display: flex; align-items: center; justify-content: center; font-size: 2.2rem; }
.fam-할머니 { background: #F3E6D8; } .fam-어머니 { background: #E3ECE4; } .fam-아버지 { background: #E2E8EF; }
.fam-role { font-family: "Gowun Batang", serif; font-size: 1.45rem; font-weight: 700; color: #1F2A33; line-height: 1.2; }
.fam-new { font-family: "Pretendard Variable", Pretendard, sans-serif; font-size: .8rem; font-weight: 600; color: #A3670A; background: #FFF3C4; border-radius: 999px; padding: .1rem .5rem; margin-left: .5rem; vertical-align: middle; }
.fam-name { font-size: 1rem; color: #1F2A33; margin-top: .2rem; }
.fam-region { font-size: .9rem; color: #5B6770; }
.fam-count { font-size: .88rem; color: #5B6770; margin-top: .25rem; }
</style>
""",
    unsafe_allow_html=True,
)

EXAMPLES = {
    "persona_c_gangbuk": ["할머니가 올해 100세가 되셨는데 강북구에서 받을 수 있는 지원이 뭐예요?"],
    "persona_a_junggu": [
        "엄마가 어제 퇴원하셨는데 혼자 계세요. 받을 수 있는 돌봄 서비스가 있을까요?",
        "중구 어르신 교통비 지원은 엄마가 얼마 받을 수 있어요?",
    ],
    "persona_b_dobong": ["아버지도 노인맞춤돌봄서비스를 받을 수 있나요?"],
}
STAMP = {"조건 충족 시 가능": ("받을 수 있어요", "stamp-ok"), "불가": ("어려워요", "stamp-no"), "추가 정보 필요": ("확인이 필요해요", "stamp-need")}
REV_LABEL = {"confirm": ("✓ 확인됨", "green"), "replace": ("✎ 수정됨", "orange"), "add": ("＋ 보강됨", "blue"), "retract": ("✕ 철회", "red")}


@st.cache_resource(show_spinner="AutoRAG 검색 서버를 준비하는 중…")
def engine():
    s = get_settings()
    cfg = write_autorag_config(s)
    mcp = MCPClient(s, cfg)
    mail_cfg = write_mail_config(s, list(family.PERSONAS))
    try:  # 메일 연결은 별도 AutoRAG 프로세스(복지 문서 검색과 섞이지 않게)
        mail = MCPClient(s, mail_cfg, agent=False, cwd=s.ws_mail)
    except Exception:
        mail = None
    pipe = Pipeline(s, mcp, QwenClient(s), mail=mail)
    pipe.mail_cfg = mail_cfg
    return s, cfg, pipe


def md(text) -> str:
    """마크다운으로 보일 글: "100~200만 원"의 ~가 취소선이 되지 않게."""
    return str(text or "").replace("~", "\\~")


def short_sources(lines: list[str]) -> str:
    """근거 줄을 문서별로 묶어 짧게: "2026년 노인맞춤돌봄서비스 사업안내_개정(…) 129·130·132쪽"."""
    order: dict[str, list[str]] = {}
    for ln in lines:
        parts = [p.strip() for p in ln.split(" · ")]
        pages = order.setdefault(parts[0], [])
        page = next((p[:-1] for p in parts[1:] if p.endswith("쪽") and p[:-1].isdigit()), None)
        if page and page not in pages:
            pages.append(page)
    return " / ".join(t + (f" {'·'.join(sorted(pg, key=int))}쪽" if pg else "") for t, pg in order.items())


def esc(text) -> str:
    return html.escape(str(text or "")).replace("**", "")


def today() -> str:
    return dt.date.today().isoformat()


# ---------------- 사이드바: 가족 서류함 ----------------
s, cfg, pipe = engine()
try:  # 화면에 AutoRAG 버전을 보여 주기 위해(2.x Agent 사용 확인)
    AUTORAG_VERSION = json.loads((s.autorag_pkg.parent / "package.json").read_text(encoding="utf-8"))["version"]
except Exception:
    AUTORAG_VERSION = "미확인"
with st.sidebar:
    persona = st.session_state.setdefault("persona", next(iter(family.PERSONAS)))
    ocr = lambda p: vision.ocr_image(s, p)  # noqa: E731
    unread = [p for pid in family.PERSONAS for p in family.image_files(s.family_docs, pid) if not vision.is_cached(s, p)]
    if unread:
        with st.spinner(f"📷 사진 서류 {len(unread)}장을 Qwen `{s.model_ocr}`로 읽는 중…"):
            for img in unread:
                try:
                    vision.ocr_image(s, img)
                except Exception:
                    pass  # 못 읽은 사진은 서류함에 "아직 읽지 못했어요"로 표시됨
    stale = [pid for pid in family.PERSONAS if not profile.is_fresh(s, pid)]
    if stale:  # 서류가 바뀐 가족만 Qwen이 다시 읽어 카드를 만든다
        with st.spinner(f"서류를 읽고 가족 카드를 만드는 중… (Qwen `{s.model_extract}`)"):
            with ThreadPoolExecutor(len(stale)) as ex:
                list(ex.map(lambda pid: profile.build(s, pipe.qwen, pid, ocr), stale))
    PROF = {pid: profile.build(s, pipe.qwen, pid, ocr) for pid in family.PERSONAS}
    P = PROF[persona]
    who = family.PERSONAS[persona]["who"]
    st.markdown(f"### 📂 {who} {P.get('name') or ''}님의 서류함")
    st.caption(f"{P.get('region') or '지역 미확인'} · 가상 인물")
    docs = family.list_docs(s.family_docs, persona, ocr=ocr)
    seen = st.session_state.setdefault("seen_files", {})
    if persona not in seen:
        seen[persona] = family.snapshot(docs)
    new_files = [d.name for d in docs if d.name not in seen[persona]]
    for d in docs:
        icon = "🆕 " if d.name in new_files else ("📷 " if d.kind == "photo" else "📄 ")
        with st.expander(icon + d.title):
            if d.kind == "photo":
                st.image(str(d.path), use_container_width=True)
                took = f" ({d.ocr_sec:.1f}초)" if d.ocr_sec else ""
                st.caption(f"카톡으로 받은 사진(가상) · Qwen `{s.model_ocr}`로 읽은 글자{took} · {d.name}")
                st.text(d.text)
            else:
                st.caption(f"가상 서류 · {d.name}")
                st.markdown(d.text)
    if new_files:
        st.success(f"새 서류 도착: {', '.join(d.title for d in docs if d.name in new_files)}")
        if st.button("새 서류 반영하기"):
            seen[persona] = family.snapshot(docs)
            st.session_state["pending_q"] = "새로 온 서류와 관련해 챙길 것이 있나요?"
            st.rerun()
    st.caption("서류함 폴더에 새 서류·사진을 넣으면 몇 초 안에 알아서 읽어요.")
    st.button("🔄 서류함 다시 읽기")

    st.markdown("### 📧 메일함")
    st.caption("AutoRAG 메일 연결(mailcrawl)로 검색" + ("" if pipe.mail else " · 연결 안 됨"))
    mails = mailbox.list_mails(s, persona)
    seen_mail = st.session_state.setdefault("seen_mail", {})
    if persona not in seen_mail:
        seen_mail[persona] = {m.name: m.mtime for m in mails}
    new_mails = [m for m in mails if seen_mail[persona].get(m.name) != m.mtime]
    for m in mails:
        with st.expander(("🆕 " if m in new_mails else "✉️ ") + m.subject):
            st.caption(f"{m.sender} · {m.date} · 가상 메일")
            st.text(m.body)
    if not mails:
        st.caption("받은 메일 없음")
    if new_mails:
        st.success(f"새 메일 {len(new_mails)}통 도착")
        if st.button("새 메일 반영하기"):
            with st.spinner("AutoRAG가 메일함을 다시 색인하는 중…"):
                ok, sec = mailbox.refresh(s, pipe.mail_cfg)
            seen_mail[persona] = {m.name: m.mtime for m in mails}
            st.session_state["mail_refresh"] = (ok, sec)
            st.session_state["pending_q"] = "새로 온 메일과 관련해 챙길 것이 있나요?"
            st.rerun()
    if "mail_refresh" in st.session_state:
        ok, sec = st.session_state["mail_refresh"]
        st.caption(f"메일 색인 {'완료' if ok else '실패'} ({sec:.0f}초)")
    st.divider()
    st.caption(f"모델 · 질문 정리 `{s.model_extract}` · 답변 `{s.model_answer}` · 재정렬 `{s.model_rerank}` · Agent `{s.model_agent}`")
    st.caption("검색 · AutoRAG (MCP, dense+sparse+BM25)")

# ---------------- 본문 ----------------
st.markdown('<div class="app-title">부모님 서류함 복지 사서</div>', unsafe_allow_html=True)
st.markdown('<div class="app-lede">부모님 서류를 먼저 읽고, 공식 문서 원문을 근거로 받을 수 있는 복지를 찾아 드려요. 먼저 빠르게 답하고, AutoRAG Agent가 근거를 더 찾아 답을 확인하고 고쳐요.</div>', unsafe_allow_html=True)



def pick_family(pid: str) -> None:
    st.session_state["persona"] = pid


def family_counts(pid: str) -> dict:
    folder = s.family_docs / pid
    names = [p.name for p in folder.glob("*") if p.is_file() and p.suffix.lower() in family.TEXT_EXT | family.IMAGE_EXT]
    photos = len(family.image_files(s.family_docs, pid))
    mails = mailbox.list_mails(s, pid)
    # 처음 본 순간의 서류·메일을 기억해 두어야, 보고 있지 않은 가족 카드에도 🆕가 뜬다
    seen_f = st.session_state.setdefault("seen_files", {}).setdefault(
        pid, {n: (folder / n).stat().st_mtime for n in names})
    seen_m = st.session_state.setdefault("seen_mail", {}).setdefault(pid, {m.name: m.mtime for m in mails})
    new = (sum(n not in seen_f for n in names) if seen_f is not None else 0) +           (sum(seen_m.get(m.name) != m.mtime for m in mails) if seen_m is not None else 0)
    return {"docs": len(names) - photos, "photos": photos, "mails": len(mails), "new": new}


st.markdown('<div class="pick-title">어느 분의 서류함을 볼까요?</div>', unsafe_allow_html=True)
st.caption("카드의 이름·나이·상황·지역은 서류함의 서류를 Qwen이 읽어 자동으로 정리한 것이에요.")
card_cols = st.columns(len(family.PERSONAS))
for col, pid in zip(card_cols, family.PERSONAS):
    who, pr = family.PERSONAS[pid]["who"], PROF[pid]
    name_line = [pr.get("name"), f"{pr['age']}세" if pr.get("age") else None, pr.get("situation")]
    c = family_counts(pid)
    chosen = pid == persona
    parts = [f"📄 서류 {c['docs']}"]
    if c["photos"]:
        parts.append(f"📷 사진 {c['photos']}")
    parts.append(f"✉️ 메일 {c['mails']}")
    new = f'<span class="fam-new">🆕 새로 온 것 {c["new"]}</span>' if c["new"] else ""
    with col.container(key=f"fam_{pid}"):
        st.markdown(
            f'<div class="fam-card{" fam-on" if chosen else ""}">'
            f'<div class="fam-avatar fam-{esc(who)}">{family.AVATAR.get(who, "🧓")}</div>'
            f'<div class="fam-body"><div class="fam-role">{esc(who)}{new}</div>'
            f'<div class="fam-name">{esc(" · ".join(x for x in name_line if x))}</div>'
            f'<div class="fam-region">{esc(pr.get("region") or "지역 미확인")}</div>'
            f'<div class="fam-count">{" · ".join(parts)}</div></div></div>',
            unsafe_allow_html=True,
        )
        st.button("✓ 보고 있어요" if chosen else f"{who} 서류함 열기", key=f"pick_{pid}",
                  on_click=pick_family, args=(pid,), disabled=chosen, use_container_width=True)

st.markdown(f'<div class="ask-title">{esc(family.PERSONAS[persona]["who"])}에 대해 물어보세요</div>', unsafe_allow_html=True)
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
    st.markdown(f'<div class="summary">{esc(ans.get("summary", ""))}</div>', unsafe_allow_html=True)
    meta = []
    if ans.get("as_of"):
        meta.append(f"기준: {ans['as_of']}")
    if res.get("top_low"):
        meta.append("⚠️ 관련 자료가 부족할 수 있어요")
    if meta:
        st.caption(" · ".join(meta))
    mats = {m["no"]: m for m in res.get("materials", [])}
    for p in ans.get("programs", []):
        word, cls = STAMP.get(p.get("eligibility"), (p.get("eligibility", ""), "stamp-need"))
        with st.container(border=True):
            st.markdown(
                f'<div class="prog-head"><div><div class="prog-name">{esc(p.get("name", ""))}</div>'
                f'<div class="prog-region">{esc(p.get("region", ""))}</div></div>'
                f'<div class="stamp {cls}">{word}</div></div>',
                unsafe_allow_html=True,
            )
            if p.get("reason"):
                st.markdown(f'<div class="why"><b>왜 그런가요?</b> {esc(p["reason"])}</div>', unsafe_allow_html=True)
            if p.get("benefit"):
                st.markdown(f"**지원 내용** {md(p['benefit'])}")
            if p.get("conditions"):
                st.markdown("**조건** " + md(" / ".join(p["conditions"])))
            if p.get("how_to_apply"):
                st.markdown(f"**신청 방법** {md(p['how_to_apply'])}")
            card = p.get("apply_card") or {}
            if any(card.get(k) for k in ("where", "contact", "documents", "deadline")) or card.get("family_can_apply") is not None:
                with st.expander("🗂 신청 준비 카드"):
                    if card.get("where"):
                        st.markdown(f"- **어디에** {md(card['where'])}")
                    if card.get("contact"):
                        st.markdown(f"- **문의** {md(card['contact'])}")
                    if card.get("documents"):
                        st.markdown("- **가져갈 서류** " + md(", ".join(card["documents"])))
                    if card.get("deadline"):
                        st.markdown(f"- **기한** {md(card['deadline'])}")
                    fca = card.get("family_can_apply")
                    if fca is not None:
                        st.markdown("- **가족이 대신 신청** " + ("할 수 있어요" if fca is True else "어려워요" if fca is False else md(str(fca))))
            st.caption("근거: " + short_sources([mats[c]["source"] for c in p.get("citations", []) if c in mats]))
    for c in ans.get("caution", []):
        st.warning(md(c))
    for n in ans.get("need_info", []):
        st.info("❓ " + md(n))
    st.markdown(f"**문의처** {md(ans.get('contact', ''))}")
    with st.expander("📜 원문 보기 (인용 대조 통과한 문장)"):
        for qt in ans.get("quotes", []):
            m = mats.get(qt.get("source"))
            st.markdown(f"> {md(qt.get('text', ''))}")
            if m:
                st.caption(f"[자료 {m['no']}] {m['source']}")
        st.divider()
        for m in res.get("materials", []):
            extra = [x for x in (m.get("license"), f"재정렬 점수 {m['score']:.2f}" if m.get("score") else "") if x]
            st.markdown(f"**[자료 {m['no']}]** {m['source']}" + (f" ({', '.join(extra)})" if extra else ""))
    if res.get("mails"):
        with st.expander(f"📧 답에 함께 쓴 메일 {len(res['mails'])}통 (AutoRAG 메일 연결)"):
            for m in res["mails"]:
                st.markdown(f"**{m['subject']}**")
                st.caption(f"{m['from']} · {m['date']}")
    if res.get("news"):
        with st.expander(f"📰 최근 기관 공지 {len(res['news'])}건 (RSS · 판정 근거 아님)", expanded=False):
            for n in res["news"]:
                st.markdown(f"**{n['title']}**")
                st.caption(f"{n['agency']} · {n['date']}")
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
        live = None
        for ev in pipe.run(q, persona, today()):
            if ev.kind == "step" and ev.name == "서류 확인":
                st.write(f"✅ 부모님 서류 확인 — {', '.join(ev.data['files'])}")
                for ph in ev.data.get("photos", []):
                    how = f"{ph['sec']:.1f}초" if ph["sec"] else "이미 읽음"
                    st.write(f"✅ Qwen API 호출 `{ev.data['ocr_model']}` — 사진 서류 {ph['name']} 글자 읽기 ({how})")
            elif ev.kind == "step" and ev.name == "메일 검색":
                found = ", ".join(m["subject"] for m in ev.data["items"]) or "관련 메일 없음"
                st.write(f"✅ AutoRAG 메일 연결 검색(mailcrawl) — {found} ({ev.data['sec']:.1f}초)")
                res["mails"] = ev.data["items"]
            elif ev.kind == "step" and ev.name == "최근 공지":
                st.write(f"✅ AutoRAG 기관 공지 RSS 검색 — 관련 소식 {len(ev.data['items'])}건 ({ev.data['sec']:.1f}초)")
                res["news"] = ev.data["items"]
            elif ev.kind == "extract":
                st.write(f"✅ Qwen API 호출 `{ev.data['model']}` — 질문 정리 ({ev.data['sec']:.1f}초)")
                res["extract"] = ev.data["extract"]
            elif ev.kind == "step" and ev.name == "문서 검색":
                st.write(f"✅ AutoRAG 검색(MCP) — 자료 {ev.data['found']}건 ({ev.data['sec']:.1f}초)")
                if ev.data["removed_region"]:
                    st.write(f"🧭 다른 지역 자료 {len(ev.data['removed_region'])}건 제외 (시·도+구 비교)")
            elif ev.kind == "materials":
                st.write(f"✅ Qwen API 호출 `qwen3-rerank` — 재정렬, 근거 {len(ev.data['items'])}개 ({ev.data['sec']:.1f}초)")
                res["materials"] = ev.data["items"]
                res["top_low"] = ev.data["low"]
            elif ev.kind == "community":
                res["community"] = ev.data
            elif ev.kind == "answer_delta":
                if live is None:
                    live = st.empty()
                m = re.search(r'"summary"\s*:\s*"((?:[^"\\]|\\.)*)', ev.data["text"])
                live.caption("✍️ 답변 작성 중… " + (m.group(1).replace("\\n", " ")[-160:] if m else ""))
            elif ev.kind == "answer":
                if live is not None:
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
        try:
            res = run_pipeline(question)
        except Exception as e:  # 시연 중 API 오류가 나도 트레이스백 대신 안내
            st.error(f"답을 만드는 중 문제가 생겼어요 ({type(e).__name__}). 잠시 뒤 같은 질문을 다시 보내 주세요.")
            res = {}
    st.session_state["result"] = res or None
    if res.get("answer") and not res.get("fixed"):
        who = family.PERSONAS[persona]["who"]
        st.session_state["agent"] = {
            "run": AgentRun(s, cfg, build_query(question, res.get("extract", {}), who)),
            "events": [], "done": False, "started": time.time(), "persona": persona,
        }
    st.rerun()

res = st.session_state.get("result")
if res and res.get("persona") == persona:
    with st.chat_message("user"):
        st.markdown(res["question"])
    with st.chat_message("assistant"):
        render_answer(res)


def docs_signature() -> str:
    """가족 서류함 폴더의 파일 목록(이름·크기·수정 시각). 바뀌면 새 서류가 들어온 것."""
    parts = []
    for pid in family.PERSONAS:
        for f in sorted((s.family_docs / pid).glob("*")):
            if f.is_file() and f.suffix.lower() in family.TEXT_EXT | family.IMAGE_EXT:
                stt = f.stat()
                parts.append(f"{pid}/{f.name}|{stt.st_size}|{stt.st_mtime_ns}")
    return "\n".join(parts)


@st.fragment(run_every=3)
def watch_docs() -> None:
    """3초마다 서류함 폴더를 보고, 새 서류·사진이 들어오면 화면 전체를 다시 그려 알아서 읽게 한다.
    파일 복사가 끝나기 전에 읽지 않도록, 같은 변화가 두 번 연속 보일 때만 반영한다."""
    sig = docs_signature()
    if sig == st.session_state.get("docs_sig"):
        st.session_state.pop("docs_sig_pending", None)
        return
    if st.session_state.get("docs_sig_pending") != sig:
        st.session_state["docs_sig_pending"] = sig
        return
    st.session_state.pop("docs_sig_pending", None)
    st.rerun(scope="app")


st.session_state["docs_sig"] = docs_signature()
watch_docs()


@st.fragment(run_every=2)
def agent_panel() -> None:
    ag = st.session_state.get("agent")
    if not ag or ag.get("persona", persona) != persona:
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
        ev = run._to_event(o)
        if ev.kind in ("revision", "final", "preliminary"):  # Agent 글에도 한자가 섞여 나와서 같은 방식으로 고침
            part = {k: ev.data[k] for k in ("reason", "text", "replacement", "answer") if isinstance(ev.data.get(k), str)}
            if langfix.fix(part, pipe.qwen, s.model_answer):
                ev.data.update(part)
        ag["events"].append(ev)
    evs = ag["events"]
    prelim = next((e for e in evs if e.kind == "preliminary"), None)
    final = next((e for e in reversed(evs) if e.kind == "final"), None)
    revs = [e for e in evs if e.kind == "revision"]
    errs = [e for e in evs if e.kind == "error"]
    progress = [e.data.get("text") for e in evs if e.kind == "progress" and e.data.get("text")]
    st.markdown("### 🔎 AutoRAG Agent 검증")
    st.caption(f"AutoRAG Agent 호출 · `autorag search \"<질문 + 서류 사실>\" --mode local --json` · "
               f"@autorag/librarian {AUTORAG_VERSION} · Agent 두뇌 모델 `{s.model_agent}` (제공 Qwen API)")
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
                st.markdown(f'<div class="rev-before">{esc(r.data["original"])}</div>', unsafe_allow_html=True)
            if r.data.get("text") or r.data.get("replacement"):
                st.markdown(f'<span class="rev-after">{esc(r.data.get("text") or r.data.get("replacement"))}</span>', unsafe_allow_html=True)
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
st.markdown('<p class="foot">공식 문서를 바탕으로 한 안내예요. 최종 지원 여부는 주민센터 등 담당 기관에서 결정해요.<br>보건복지부 자료는 공공누리 조건에 따라 출처를 표시해요. 서류함의 인물과 서류는 모두 가상이에요.</p>', unsafe_allow_html=True)
