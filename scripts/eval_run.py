"""평가셋(prep/eval/eval_v2.jsonl)으로 1차 답(파이프라인)과 AutoRAG Agent를 채점한다.

결정적 지표만 계산한다(Qwen 심판·사람 검수는 하지 않음):
- intent 정확도, 답함/거절(can_answer) 정확도
- must_include 값 포함률, distractor 값 노출률, 판정(verdict) 정확도
- 근거 문서 재현율(파일 단위, retrieval_gt의 AND 묶음 중 맞춘 비율), 오답 문서 인용률
- 검색 1등 점수(top_score) 분포 → "자료가 부족할 수 있어요" 경고 기준을 dev에서 정하는 데 씀

사용: python scripts/eval_run.py --split all --workers 3 [--agent report]
결과: runs/eval_<시각>/results.jsonl, summary.md
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import re
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from difflib import SequenceMatcher
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from core import family  # noqa: E402
from core.agent import AgentRun, build_query  # noqa: E402
from core.mcp_client import MCPClient  # noqa: E402
from core.pipeline import Pipeline  # noqa: E402
from core.qwen import QwenClient  # noqa: E402
from core.settings import get_settings, write_autorag_config, write_mail_config  # noqa: E402

NO_PERSONA = "_eval_no_persona"  # 서류함 없음(빈 폴더 취급)
ABSTAIN = re.compile(r"확인되지 않|찾지 못|(자료|문서|원문|색인)[^.\n]{0,12}없|나와 있지 않|확인할 수 없|알 수 없|발표되지 않|공고되지 않")


def stem(name: str) -> str:
    return re.sub(r"\.(md|pdf|hwpx?|txt|xml|json)$", "", (name or "").lower())


_MAN = re.compile(r"(\d+(?:\.\d+)?)\s*만\s*(?:(\d)\s*천\s*(?:(\d)\s*백)?|(\d[\d,]{0,4}))?")
_PLAIN = re.compile(r"(?<![\d.])(\d{1,3}(?:,\d{3})+|\d{4,})(?![\d.])")


def amounts(text: str) -> set[int]:
    """글 속 금액을 원 단위 정수로: "34만2,510원"·"34만 9천7백"·"1,000,000원"·"30만 원"."""
    vals: set[int] = set()
    for m in _MAN.finditer(text):
        v = float(m.group(1)) * 10000
        if m.group(2):
            v += int(m.group(2)) * 1000 + int(m.group(3) or 0) * 100
        elif m.group(4):
            v += int(m.group(4).replace(",", ""))
        vals.add(int(round(v)))
    text_wo = _MAN.sub(" ", text)
    for m in _PLAIN.finditer(text_wo):
        vals.add(int(m.group(1).replace(",", "")))
    return vals


def leaked(values, text: str) -> bool:
    found = amounts(text)
    return any((v in found) if isinstance(v, int) else (str(v) in text) for v in values if v)


def answer_text(ans: dict) -> str:
    return json.dumps({k: v for k, v in ans.items() if not k.startswith("_")}, ensure_ascii=False)


def score(row: dict, out: dict) -> dict:
    ans = out.get("answer") or {}
    text = answer_text(ans) if ans else (out.get("reply") or "")
    sc: dict = {}
    sc["intent_ok"] = (out.get("intent") or "welfare") == row["expected_intent"]
    if row["answerable"] is not None and row["expected_intent"] == "welfare":
        ca = ans.get("can_answer")
        # can_answer가 빠진 답은 내용으로 판단: 제도가 있거나, 요약이 "확인되지 않습니다"류가 아니면 답한 것
        said = bool(ca) if ca is not None else bool(ans.get("programs")) or not ABSTAIN.search(ans.get("summary") or "")
        sc["can_answer_ok"] = said == row["answerable"]
    if row["answerable"] and row.get("must_include_regex"):
        sc["must_hit"] = all(re.search(rx, text) for rx in row["must_include_regex"])
    if row.get("distractor_values"):
        sc["distractor_leak"] = leaked(row["distractor_values"], text)
    if row.get("gold_verdicts"):
        progs = ans.get("programs") or []
        ok = 0
        for g in row["gold_verdicts"]:
            best = max(progs, key=lambda p: SequenceMatcher(None, g["program"], p.get("name", "")).ratio(), default=None)
            if best and SequenceMatcher(None, g["program"], best.get("name", "")).ratio() >= 0.3 and (best.get("eligibility") or best.get("verdict")) == g["verdict"]:
                ok += 1
        sc["verdict_acc"] = ok / len(row["gold_verdicts"])
    files = [stem(f) for f in out.get("files", [])]
    if row.get("retrieval_gt"):
        groups = row["retrieval_gt"]
        hit = sum(any(stem(e["file"]) in files for e in grp) for grp in groups)
        sc["recall_file"] = hit / len(groups)
    if row.get("distractor_docs"):
        sc["distractor_doc_hit"] = any(stem(d) in files for d in row["distractor_docs"])
    return sc


def run_pipeline(pipe: Pipeline, row: dict) -> dict:
    persona = row.get("persona_folder") or NO_PERSONA
    out: dict = {"intent": None, "files": [], "top_score": None}
    t = time.time()
    try:
        for ev in pipe.run(row["question"], persona):
            d = ev.data if isinstance(ev.data, dict) else {}
            if ev.kind == "extract":
                out["extract"] = d["extract"]
                out["intent"] = d["extract"].get("intent")
            elif ev.kind == "materials":
                out["top_score"] = d.get("top_score")
                out["files"] = [i.get("file") for i in d.get("items", [])]
            elif ev.kind == "answer":
                out["answer"] = d.get("answer")
            elif ev.kind == "done" and ev.name == "fixed":
                out["intent"] = d.get("intent")
                out["reply"] = d.get("reply")
    except Exception as e:
        out["error"] = f"{type(e).__name__}: {str(e)[:200]}"
    out["sec"] = round(time.time() - t, 1)
    return out


def run_agent(s, cfg, row: dict, ext: dict) -> dict:
    who = family.PERSONAS.get(row.get("persona_folder") or "", {}).get("who", "부모님")
    run = AgentRun(s, cfg, build_query(row["question"], ext or {}, who))
    out = {"revisions": [], "preliminary": None, "final": None, "error": None}
    for ev in run.events(timeout=420):
        if ev.kind == "preliminary":
            out["preliminary"] = ev.data.get("answer")
            out["prelim_sec"] = ev.sec
        elif ev.kind == "revision":
            out["revisions"].append(ev.data.get("op") or "?")
        elif ev.kind == "final":
            out["final"] = ev.data.get("answer")
        elif ev.kind == "error":
            out["error"] = ev.data.get("message")
    out["sec"] = run.elapsed
    return out


def score_agent(row: dict, ag: dict) -> dict:
    text = ag.get("final") or ""
    sc = {"done": bool(text) and not ag.get("error"), "verify_leak": bool(re.search(r"검증 결과|Verification", text))}
    if row["answerable"] and row.get("must_include_regex"):
        sc["must_hit"] = all(re.search(rx, text) for rx in row["must_include_regex"])
    if row["answerable"] is False:
        sc["abstain_ok"] = bool(ABSTAIN.search(text))
    if row.get("distractor_values"):
        sc["distractor_leak"] = leaked(row["distractor_values"], text)
    return sc


def mean(xs):
    xs = [float(x) for x in xs if x is not None]
    return (sum(xs) / len(xs), len(xs)) if xs else (None, 0)


def fmt(m):
    v, n = m
    return "—" if v is None else f"{v * 100:.0f}% (n={n})"


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--split", default="all", choices=["all", "dev", "report"])
    ap.add_argument("--workers", type=int, default=3)
    ap.add_argument("--agent", default="", choices=["", "report", "all"], help="Agent도 돌릴 묶음")
    ap.add_argument("--agent-workers", type=int, default=2)
    ap.add_argument("--ids", default="", help="쉼표로 구분한 문항 id만")
    ap.add_argument("--rescore", default="", help="이미 돌린 runs/eval_* 폴더: 모델을 다시 부르지 않고 채점만 다시")
    ap.add_argument("--retry-errors", action="store_true", help="--rescore와 함께: 오류 난 문항만 1차 답을 다시 받기")
    a = ap.parse_args()

    s = get_settings()
    src = Path(__file__).resolve().parents[1] / "prep" / "eval" / "eval_v2.jsonl"  # 저장소에 포함
    rows = [json.loads(l) for l in open(src, encoding="utf-8")]
    if a.split != "all":
        rows = [r for r in rows if r["split"] == a.split]
    if a.ids:
        keep = set(a.ids.split(","))
        rows = [r for r in rows if r["id"] in keep]
    if a.rescore:
        rescore(s, rows, Path(a.rescore), a.retry_errors, a.workers)
        return
    out_dir = Path(__file__).resolve().parents[1] / "runs" / f"eval_{dt.datetime.now():%Y%m%d_%H%M}"
    out_dir.mkdir(parents=True, exist_ok=True)

    cfg = write_autorag_config(s)
    mcp = MCPClient(s, cfg)
    mail = MCPClient(s, write_mail_config(s, list(family.PERSONAS)), agent=False, cwd=s.ws_mail)
    qwen = QwenClient(s)
    pipe_p = Pipeline(s, mcp, qwen, mail=mail)   # 서류함 있는 문항: 메일·RSS 포함
    pipe_n = Pipeline(s, mcp, qwen, mail=None)   # 서류함 없는 일반 문항

    t0 = time.time()

    def one(row):
        out = run_pipeline(pipe_p if row.get("persona_folder") else pipe_n, row)
        res = {"id": row["id"], "split": row["split"], "category": row["category"], "answerable": row["answerable"],
               "out": out, "score": score(row, out)}
        print(f"  {row['id']:4s} {out['sec']:5.1f}s top={out['top_score']} {res['score']}"
              + (f" ERROR {out['error']}" if out.get("error") else ""), flush=True)
        return res

    print(f"1차 답 {len(rows)}문항 (동시 {a.workers})")
    with ThreadPoolExecutor(a.workers) as ex:
        results = list(ex.map(one, rows))

    if a.agent:
        targets = [r for r in rows if a.agent == "all" or r["split"] == "report"]
        byid = {r["id"]: r for r in results}
        print(f"AutoRAG Agent {len(targets)}문항 (동시 {a.agent_workers})")

        def agent_one(row):
            ag = run_agent(s, cfg, row, byid[row["id"]]["out"].get("extract"))
            byid[row["id"]]["agent"] = ag
            byid[row["id"]]["agent_score"] = score_agent(row, ag)
            print(f"  {row['id']:4s} {ag['sec']:5.1f}s rev={ag['revisions']} {byid[row['id']]['agent_score']}"
                  + (f" ERROR {ag['error']}" if ag.get("error") else ""), flush=True)

        with ThreadPoolExecutor(a.agent_workers) as ex:
            list(ex.map(agent_one, targets))

    write_report(results, rows, out_dir, time.time() - t0)


def rescore(s, rows, out_dir: Path, retry_errors: bool, workers: int) -> None:
    byrow = {r["id"]: r for r in rows}
    results = [json.loads(l) for l in open(out_dir / "results.jsonl", encoding="utf-8")]
    results = [r for r in results if r["id"] in byrow]
    if retry_errors:
        def empty(r):  # 오류, 또는 복지 질문인데 요약·제도가 모두 빈 답(응답 형식 문제)
            a = r["out"].get("answer") or {}
            return bool(r["out"].get("error")) or (byrow[r["id"]]["expected_intent"] == "welfare"
                                                    and not (a.get("summary") or a.get("programs")))
        bad = [r for r in results if empty(r)]
        print(f"오류 난 {len(bad)}문항 다시: {[r['id'] for r in bad]}")
        cfg = write_autorag_config(s)
        mcp = MCPClient(s, cfg)
        mail = MCPClient(s, write_mail_config(s, list(family.PERSONAS)), agent=False, cwd=s.ws_mail)
        qwen = QwenClient(s)
        pipe_p, pipe_n = Pipeline(s, mcp, qwen, mail=mail), Pipeline(s, mcp, qwen, mail=None)

        def redo(r):
            row = byrow[r["id"]]
            r["error_before_retry"] = r["out"].get("error")
            r["out"] = run_pipeline(pipe_p if row.get("persona_folder") else pipe_n, row)
            print(f"  {r['id']:4s} {r['out']['sec']:5.1f}s" + (f" ERROR {r['out']['error']}" if r["out"].get("error") else " ok"), flush=True)

        with ThreadPoolExecutor(workers) as ex:
            list(ex.map(redo, bad))
    for r in results:
        r["score"] = score(byrow[r["id"]], r["out"])
        if "agent" in r:
            r["agent_score"] = score_agent(byrow[r["id"]], r["agent"])
    write_report(results, rows, out_dir, 0.0)


def write_report(results, rows, out_dir: Path, elapsed: float) -> None:
    t0 = time.time() - elapsed
    with open(out_dir / "results.jsonl", "w", encoding="utf-8") as f:
        for r in results:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")

    # --- 요약 ---
    lines = [f"# 평가 결과 ({dt.datetime.now():%Y-%m-%d %H:%M}, {len(rows)}문항, {time.time() - t0:.0f}초)", ""]
    for split in ["dev", "report", "all"]:
        rs = [r for r in results if split == "all" or r["split"] == split]
        if not rs:
            continue
        g = lambda k: mean([r["score"].get(k) for r in rs])  # noqa: E731
        lines += [f"## 1차 답 · {split} ({len(rs)}문항)",
                  f"- intent 정확도: {fmt(g('intent_ok'))}",
                  f"- 답함/거절 정확도: {fmt(g('can_answer_ok'))}",
                  f"- 꼭 들어갈 값 포함: {fmt(g('must_hit'))}",
                  f"- 판정 정확도: {fmt(g('verdict_acc'))}",
                  f"- 근거 문서 재현율(파일): {fmt(g('recall_file'))}",
                  f"- 함정 값 노출(낮을수록 좋음): {fmt(g('distractor_leak'))}",
                  f"- 함정 문서 검색(낮을수록 좋음): {fmt(g('distractor_doc_hit'))}",
                  f"- 오류: {sum(1 for r in rs if r['out'].get('error'))}건, 시간 중앙값 "
                  f"{sorted(r['out']['sec'] for r in rs)[len(rs) // 2]}초", ""]
        ag = [r for r in rs if "agent_score" in r]
        if ag:
            h = lambda k: mean([r["agent_score"].get(k) for r in ag])  # noqa: E731
            secs = sorted(r["agent"]["sec"] for r in ag)
            revs = [k for r in ag for k in r["agent"]["revisions"]]
            lines += [f"## AutoRAG Agent · {split} ({len(ag)}문항, 1회씩)",
                      f"- 끝까지 완료: {fmt(h('done'))}",
                      f"- 꼭 들어갈 값 포함(답할 수 있는 문항): {fmt(h('must_hit'))}",
                      f"- 답 없음 문항에서 없다고 답함: {fmt(h('abstain_ok'))}",
                      f"- 함정 값 노출: {fmt(h('distractor_leak'))}",
                      f"- 내부 검증 문장 노출: {fmt(h('verify_leak'))}",
                      f"- 수정 이벤트: {len(revs)}건 {dict((k, revs.count(k)) for k in set(revs))}",
                      f"- 시간 p50 {secs[len(secs) // 2]}초 / 최대 {secs[-1]}초", ""]
    lines += ["## top_score (검색 1등 점수) 분포", "| id | split | 답 가능 | top_score |", "|---|---|---|---|"]
    for r in sorted(results, key=lambda r: (r["out"]["top_score"] is None, -(r["out"]["top_score"] or 0))):
        lines.append(f"| {r['id']} | {r['split']} | {r['answerable']} | {r['out']['top_score']} |")
    (out_dir / "summary.md").write_text("\n".join(lines), encoding="utf-8")
    print("\n".join(lines[:40]))
    print("→", out_dir)


if __name__ == "__main__":
    main()
