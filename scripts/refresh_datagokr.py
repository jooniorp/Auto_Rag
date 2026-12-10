"""공공데이터포털 복지서비스 다시 받기: 바뀐 것만 상세 조회 → 마크다운 → AutoRAG 반영.

목록 조회(지자체 10회 + 중앙부처 1회)로 무엇이 바뀌었는지 먼저 알아내고,
상세 조회는 필요한 것만 한다(개발계정 상세 조회 한도: 하루 100건).

- 지자체(서울·노년): 목록에 lastModYmd(최종 수정일)가 있음 → 새 서비스 + 수정일이 바뀐 것만 상세 조회.
- 중앙부처(노년): 목록·상세 모두 수정일이 없음 → 새 서비스는 바로, 기존 것은
  가장 오래전에 확인한 것부터 하루 --recheck 건씩 돌아가며 다시 받아 내용이 바뀌었는지 비교.

사용:
  python scripts/refresh_datagokr.py --dry-run          # 목록만 받아 무엇을 받을지 보여 줌(상세 조회 0건)
  python scripts/refresh_datagokr.py                    # 실제로 받고 마크다운 갱신
  python scripts/refresh_datagokr.py --autorag-refresh  # 끝나면 AutoRAG 색인까지 갱신(바뀐 파일만 다시 색인)
매일 1번 Windows 작업 스케줄러로 돌리는 것을 전제로 한다.
"""
from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import os
import re
import subprocess
import sys
import time
import xml.etree.ElementTree as ET
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from core.settings import autorag_env, get_settings, load_env  # noqa: E402

API = "https://apis.data.go.kr/B554287"
LOCAL_LIST = API + "/LocalGovernmentWelfareInformations/LcgvWelfarelist"
LOCAL_DETAIL = API + "/LocalGovernmentWelfareInformations/LcgvWelfaredetailed"
NAT_LIST = API + "/NationalWelfareInformationsV001/NationalWelfarelistV001"
NAT_DETAIL = API + "/NationalWelfareInformationsV001/NationalWelfaredetailedV001"


def now() -> str:
    return dt.datetime.now().astimezone().isoformat(timespec="seconds")


class Api:
    def __init__(self, key: str, log: Path):
        self.key, self.log, self.calls = key, log, {"list": 0, "detail": 0}
        self.http = httpx.Client(timeout=60)

    def get(self, url: str, params: dict, kind: str) -> ET.Element:
        # 인코딩 키(%) → URL에 그대로 붙인다(다시 인코딩하면 SERVICE_KEY_IS_NOT_REGISTERED_ERROR)
        q = "&".join(f"{k}={v}" for k, v in params.items())
        r = self.http.get(f"{url}?serviceKey={self.key}&{q}")
        self.calls[kind] += 1
        with self.log.open("a", encoding="utf-8") as f:
            f.write(f"refresh {kind} {url.rsplit('/', 1)[-1]} http={r.status_code} {now()}\n")
        r.raise_for_status()
        return ET.fromstring(r.content)


def text(el: ET.Element, tag: str) -> str:
    return (el.findtext(tag) or "").strip()


def is_elderly(item: ET.Element) -> bool:
    return "노년" in (text(item, "lifeArray") + text(item, "lifeNmArray"))


def fetch_lists(api: Api) -> tuple[dict, dict]:
    local, page = {}, 1
    while True:
        root = api.get(LOCAL_LIST, {"pageNo": page, "numOfRows": 500}, "list")
        items = root.findall(".//servList")
        for it in items:
            if is_elderly(it) and text(it, "ctpvNm") == "서울특별시":
                local[text(it, "servId")] = {"name": text(it, "servNm"), "lastModYmd": text(it, "lastModYmd")}
        total = int(text(root, "totalCount") or 0)
        if page * 500 >= total or not items:
            break
        page += 1
    root = api.get(NAT_LIST, {"callTp": "L", "srchKeyCode": "001", "pageNo": 1, "numOfRows": 500}, "list")
    national = {text(it, "servId"): {"name": text(it, "servNm"), "first": text(it, "svcfrstRegTs")}
                for it in root.findall(".//servList") if is_elderly(it)}
    return local, national


# ---------------- 상세 XML → 마크다운(12-06 변환과 같은 모양) ----------------
def tidy(s: str) -> str:
    """API 원문은 줄바꿈이 빠져 있어 번호·기호 앞에만 줄바꿈을 넣는다(내용은 바꾸지 않음)."""
    s = (s or "").strip()
    s = re.sub(r"(?<!^)(?<!\n)(?=(?:\d{1,2}\. |\d{1,2}\) |[○※■●▶] ))", "\n", s)
    return s or "미확인"


def ymd(s: str) -> str:
    return f"{s[:4]}-{s[4:6]}-{s[6:8]}" if len(s) == 8 else (s or "미확인")


def rel_list(root: ET.Element, tag: str) -> list[str]:
    out = []
    for el in root.findall(tag):
        name, cn = text(el, "wlfareInfoReldNm"), text(el, "wlfareInfoReldCn")
        if name or cn:
            out.append(f"- {name}: {cn}" if cn else f"- {name}")
    return out


def local_md(root: ET.Element, collected: str) -> str:
    sid, region = text(root, "servId"), f"{text(root, 'ctpvNm')} {text(root, 'sggNm')}".strip()
    lines = [
        f"# {text(root, 'servNm')} ({region})", "",
        f"- 구분: 지자체 복지서비스 · {region}",
        f"- 담당: {text(root, 'bizChrDeptNm') or '미확인'}",
        f"- 생애주기: {text(root, 'lifeNmArray') or '미확인'} · 대상 특성: {text(root, 'trgterIndvdlNmArray') or '미확인'} · 관심주제: {text(root, 'intrsThemaNmArray') or '미확인'}",
        f"- 지원 방식: {text(root, 'srvPvsnNm') or '미확인'} · 지원 주기: {text(root, 'sprtCycNm') or '미확인'} · 신청 방법: {text(root, 'aplyMtdNm') or '미확인'}",
        f"- 시행 기간: {ymd(text(root, 'enfcBgngYmd'))} ~ {ymd(text(root, 'enfcEndYmd'))}",
        f"- 정보 최종 수정일: {ymd(text(root, 'lastModYmd'))}",
        f"- 서비스 ID: {sid}",
        f"- 출처: 공공데이터포털 「한국사회보장정보원_지자체복지서비스」 API ({collected} 수집)", "",
        "## 서비스 요약", tidy(text(root, "servDgst")), "",
        "## 지원 대상", tidy(text(root, "sprtTrgtCn")), "",
        "## 선정 기준", tidy(text(root, "slctCritCn")), "",
        "## 지원 내용", tidy(text(root, "alwServCn")), "",
        "## 신청 방법", tidy(text(root, "aplyMtdCn")), "",
    ]
    for title, tag in (("근거 법령·조례", "baslawList"), ("문의처", "inqplCtadrList"), ("서식·첨부", "basfrmList")):
        items = rel_list(root, tag)
        if items:
            lines += [f"## {title}", *items, ""]
    return "\n".join(lines)


def national_md(root: ET.Element, collected: str) -> str:
    sid = text(root, "servId")
    lines = [
        f"# {text(root, 'servNm')} (중앙부처)", "",
        "- 구분: 중앙부처 복지서비스 · 전국",
        f"- 소관: {text(root, 'jurMnofNm') or '미확인'}",
        f"- 생애주기: {text(root, 'lifeArray') or '미확인'} · 대상 특성: {text(root, 'trgterIndvdlArray') or '미확인'} · 관심주제: {text(root, 'intrsThemaArray') or '미확인'}",
        f"- 지원 방식: {text(root, 'srvPvsnNm') or '미확인'} · 지원 주기: {text(root, 'sprtCycNm') or '미확인'}",
        f"- 기준 연도: {text(root, 'crtrYr') or '미확인'}",
        f"- 대표 문의: {text(root, 'rprsCtadr') or '미확인'}",
        f"- 서비스 ID: {sid}",
        f"- 출처: 공공데이터포털 「한국사회보장정보원_중앙부처복지서비스」 API ({collected} 수집)", "",
        "## 서비스 개요", tidy(text(root, "wlfareInfoOutlCn")), "",
        "## 지원 대상", tidy(text(root, "tgtrDtlCn")), "",
        "## 선정 기준", tidy(text(root, "slctCritCn")), "",
        "## 지원 내용", tidy(text(root, "alwServCn")), "",
    ]
    apply = [f"- {text(e, 'servSeDetailNm')}: {text(e, 'servSeDetailLink')}" for e in root.findall("applmetList")]
    if apply:
        lines += ["## 신청 방법", *apply, ""]
    for title, tag in (("근거 법령", "baslawList"), ("문의처", "inqplCtadrList"),
                       ("관련 누리집", "inqplHmpgReldList"), ("서식·자료", "basfrmList")):
        items = [f"- {text(e, 'servSeDetailNm')}: {text(e, 'servSeDetailLink')}".rstrip(": ") for e in root.findall(tag)]
        if items:
            lines += [f"## {title}", *items, ""]
    return "\n".join(lines)


def content_hash(xml: bytes) -> str:
    # 같은 모양으로 다시 써서 비교(원본 파일과 새로 받은 것의 선언·공백 차이 무시), 조회수(inqNum)는 빼고
    canon = ET.tostring(ET.fromstring(xml), encoding="utf-8")
    return hashlib.sha256(re.sub(rb"<inqNum>[^<]*</inqNum>", b"", canon)).hexdigest()


def same_doc(old: str, new: str) -> bool:
    """수집일 줄과 공백·줄바꿈을 빼고 같은 문서인지."""
    def norm(t: str) -> str:
        t = re.sub(r"- 출처: .*", "", t)
        return re.sub(r"\s+", "", t)
    return norm(old) == norm(new)


def load_state(raw: Path) -> dict:
    path = raw / "state.json"
    if path.exists():
        return json.loads(path.read_text(encoding="utf-8"))
    state = {"local": {}, "national": {}}  # 처음: 이미 받은 상세 XML에서 만든다
    for p in (raw / "local_detail").glob("*.xml"):
        root = ET.fromstring(p.read_bytes())
        state["local"][p.stem] = {"lastModYmd": text(root, "lastModYmd"), "hash": content_hash(p.read_bytes())}
    for p in (raw / "national_detail").glob("*.xml"):
        checked = dt.datetime.fromtimestamp(p.stat().st_mtime).astimezone().isoformat(timespec="seconds")
        state["national"][p.stem] = {"checked": checked, "hash": content_hash(p.read_bytes())}
    return state


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true", help="목록만 받아 계획을 보여 줌")
    ap.add_argument("--max-detail", type=int, default=90, help="이번에 할 상세 조회 최대 건수(일 한도 100)")
    ap.add_argument("--recheck", type=int, default=20, help="중앙부처 기존 서비스 중 다시 확인할 건수")
    ap.add_argument("--autorag-refresh", action="store_true", help="끝나면 AutoRAG 색인 갱신")
    a = ap.parse_args()

    load_env()
    s = get_settings()
    key = os.environ.get("DATA_GO_KR_KEY")
    if not key:
        sys.exit("DATA_GO_KR_KEY가 .env에 없습니다.")
    raw = s.hk_root / "data_raw" / "datagokr"
    out = s.corpus / "datagokr"
    api = Api(key, raw / "calls.log")
    state = load_state(raw)

    local, national = fetch_lists(api)
    plan_local = [sid for sid, v in local.items()
                  if sid not in state["local"] or state["local"][sid].get("lastModYmd") != v["lastModYmd"]]
    new_nat = [sid for sid in national if sid not in state["national"]]
    old_nat = sorted((sid for sid in national if sid in state["national"]),
                     key=lambda x: state["national"][x].get("checked", ""))[: a.recheck]
    plan = [("local", x) for x in plan_local] + [("national", x) for x in new_nat] + [("national", x) for x in old_nat]
    plan = plan[: a.max_detail]
    gone = [x for x in state["local"] if x not in local] + [x for x in state["national"] if x not in national]

    print(f"목록 조회 {api.calls['list']}회 · 서울 지자체 노년 {len(local)}건 · 중앙부처 노년 {len(national)}건")
    print(f"상세 조회 계획 {len(plan)}건: 지자체 새것/수정 {len(plan_local)} · 중앙부처 새것 {len(new_nat)} · 중앙부처 다시 확인 {len(old_nat)}")
    if gone:
        print(f"목록에서 사라진 서비스 {len(gone)}건(파일은 지우지 않고 보고만 함): {', '.join(gone[:10])}")
    for kind, sid in plan[:15]:
        name = (local if kind == "local" else national).get(sid, {}).get("name", "")
        print(f"  - {kind} {sid} {name}")
    if a.dry_run:
        return

    collected = dt.date.today().isoformat()
    changed = []
    for kind, sid in plan:
        url, params = (LOCAL_DETAIL, {"servId": sid}) if kind == "local" else (NAT_DETAIL, {"callTp": "D", "servId": sid})
        try:
            root = api.get(url, params, "detail")
        except Exception as e:
            print(f"  ! {sid} 상세 실패: {e}")
            continue
        if text(root, "resultCode") not in ("0", "00", ""):
            print(f"  ! {sid} 결과 코드 {text(root, 'resultCode')} {text(root, 'resultMessage')}")
            continue
        xml = ET.tostring(root, encoding="utf-8")
        h = content_hash(xml)
        st = state[kind].setdefault(sid, {})
        st["checked"] = now()
        if kind == "local":
            st["lastModYmd"] = text(root, "lastModYmd")
        st["hash"] = h
        md = local_md(root, collected) if kind == "local" else national_md(root, collected)
        md_path = out / f"datagokr_{kind}_{sid.lower()}.md"
        if md_path.exists() and same_doc(md_path.read_text(encoding="utf-8"), md):
            continue  # 다시 받아 봤지만 내용이 같음(수집일·공백만 다름) → 파일을 건드리지 않아 다시 색인하지 않음
        (raw / f"{kind}_detail").mkdir(parents=True, exist_ok=True)
        (raw / f"{kind}_detail" / f"{sid}.xml").write_bytes(xml)
        md_path.write_text(md, encoding="utf-8", newline="\n")
        changed.append(sid)
        time.sleep(0.2)

    raw.mkdir(parents=True, exist_ok=True)
    (raw / "state.json").write_text(json.dumps(state, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"상세 조회 {api.calls['detail']}회 · 내용이 바뀐 문서 {len(changed)}건: {', '.join(changed[:20])}")

    if a.autorag_refresh and changed:
        cfg = s.autorag_home / "config_app.json"
        t = time.time()
        r = subprocess.run([str(s.node_bin / "node.exe"), str(s.autorag_pkg / "cli" / "index.js"), "refresh", "--json"],
                           cwd=str(s.ws_dense), env=autorag_env(s, cfg), capture_output=True, text=True, encoding="utf-8")
        print(f"AutoRAG refresh exit={r.returncode} {time.time() - t:.0f}초")


if __name__ == "__main__":
    main()
