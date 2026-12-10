"""민간기관(복지관·언론 보도 등) 정보 점검: 원본 페이지가 바뀌었는지 확인하고 다시 볼 목록을 만든다.

민간기관 자료(corpus/community/*.md)는 공식 고시가 아니라 사람이 홈페이지를 읽고 요약한 것이라
자동으로 덮어쓰지 않는다. 대신
  1) 각 문서의 "출처:" 줄에 있는 주소를 다시 열어 본문이 바뀌었는지(해시) 비교하고,
  2) "정보 확인일"이 오래된 문서(--max-age 일, 기본 30일)를 골라
"다시 확인할 문서" 목록을 보여 준다. 사람이(또는 Qwen 초안 + 사람 검토로) 요약을 고치고 확인일을 바꾸면
AutoRAG watch/refresh가 그 파일만 다시 색인한다.

사이트가 자동 접속을 막으면(403 등) 우회하지 않고 "직접 확인 필요"로 보고한다.

사용: python scripts/check_private_pages.py [--max-age 30]
일주일에 1번 Windows 작업 스케줄러로 돌리는 것을 전제로 한다.
"""
from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import html
import json
import re
import sys
from pathlib import Path
from urllib.parse import urljoin

import httpx

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from core.settings import get_settings  # noqa: E402

URL = re.compile(r"https?://[^\s,)」]+|(?<=[\s,])/[A-Za-z0-9_./?=&-]+")


def page_text(raw: str) -> str:
    raw = re.sub(r"(?is)<(script|style|noscript)[^>]*>.*?</\1>", " ", raw)
    raw = re.sub(r"(?s)<[^>]+>", " ", raw)
    return re.sub(r"\s+", " ", html.unescape(raw)).strip()


def sources(md: str) -> list[str]:
    line = next((l for l in md.splitlines() if l.startswith("- 출처:")), "")
    urls, base = [], None
    for u in URL.findall(" " + line):
        if u.startswith("http"):
            base = u
            urls.append(u)
        elif base:
            urls.append(urljoin(base, u))
    return urls


def checked_date(md: str) -> dt.date | None:
    m = re.search(r"정보 확인일: (\d{4}-\d{2}-\d{2})", md)
    return dt.date.fromisoformat(m.group(1)) if m else None


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--max-age", type=int, default=30, help="확인일이 이 날수보다 오래되면 다시 확인")
    a = ap.parse_args()
    s = get_settings()
    state_path = s.hk_root / "data_raw" / "private" / "page_state.json"
    state = json.loads(state_path.read_text(encoding="utf-8")) if state_path.exists() else {}
    http = httpx.Client(timeout=20, follow_redirects=True, headers={"User-Agent": "Mozilla/5.0 (welfare-librarian page check)"})
    today = dt.date.today()
    report = {"바뀜": [], "처음 기록": [], "그대로": [], "직접 확인 필요": [], "확인일 오래됨": []}

    for md_path in sorted((s.corpus / "community").glob("*.md")):
        md = md_path.read_text(encoding="utf-8")
        d = checked_date(md)
        if d is None or (today - d).days > a.max_age:
            report["확인일 오래됨"].append(f"{md_path.name} (확인일 {d or '없음'})")
        for url in sources(md):
            try:
                r = http.get(url)
                if r.status_code != 200:
                    report["직접 확인 필요"].append(f"{md_path.name} ← {url} (HTTP {r.status_code})")
                    continue
                h = hashlib.sha256(page_text(r.text).encode()).hexdigest()
            except Exception as e:
                report["직접 확인 필요"].append(f"{md_path.name} ← {url} ({type(e).__name__})")
                continue
            old = state.get(url)
            state[url] = {"hash": h, "seen": today.isoformat(), "doc": md_path.name}
            key = "처음 기록" if old is None else ("그대로" if old["hash"] == h else "바뀜")
            report[key].append(f"{md_path.name} ← {url}")

    state_path.parent.mkdir(parents=True, exist_ok=True)
    state_path.write_text(json.dumps(state, ensure_ascii=False, indent=1), encoding="utf-8")
    for k, items in report.items():
        print(f"[{k}] {len(items)}건")
        for x in items[:20]:
            print("  -", x)


if __name__ == "__main__":
    main()
