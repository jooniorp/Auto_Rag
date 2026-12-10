"""터미널에서 엔진 시험: python try_question.py <인물폴더> "<질문>" [--agent]"""
from __future__ import annotations

import json
import sys
import time

from core.mcp_client import MCPClient
from core.pipeline import Pipeline
from core.qwen import QwenClient
from core.settings import get_settings, write_autorag_config


def main() -> None:
    persona, question = sys.argv[1], sys.argv[2]
    s = get_settings()
    cfg = write_autorag_config(s)
    mcp = MCPClient(s, cfg)
    try:
        pipe = Pipeline(s, mcp, QwenClient(s))
        out = {"persona": persona, "question": question, "events": []}
        for ev in pipe.run(question, persona):
            if ev.kind == "answer_delta":
                continue
            out["events"].append({"kind": ev.kind, "name": ev.name, "data": ev.data})
            if ev.kind == "materials":
                print(f"[{ev.name}] top_score={ev.data['top_score']}")
                for it in ev.data["items"]:
                    print(f"  {it['no']}. ({it['score']}) {it['source'][:90]}")
            elif ev.kind == "answer":
                a = ev.data["answer"]
                print("[요약]", a.get("summary"))
                for p in a.get("programs", []):
                    print(f"  - {p.get('name')} | {p.get('eligibility')} | {p.get('reason')} | 인용 {p.get('citations')}")
                print("  caution:", a.get("caution"), "| need_info:", a.get("need_info"))
                print("  quotes kept", len(a.get("quotes", [])), "dropped", len(a.get("_dropped_quotes", [])))
            elif ev.kind == "done":
                print("[시간]", ev.data.get("timings") or ev.data)
            else:
                print(f"[{ev.name}]", json.dumps(ev.data, ensure_ascii=False)[:300])
        path = s.runs_dir / f"try_{persona}_{int(time.time())}.json"
        path.write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
        print("saved", path)
    finally:
        mcp.close()


if __name__ == "__main__":
    main()
