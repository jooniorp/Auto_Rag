"""설정: .env를 읽고, AutoRAG 설정 파일을 .env 값으로 만들어 준다.

키 값은 어디에도 쓰지 않는다. AutoRAG 설정에는 키 '환경변수 이름'만 들어간다.
"""
from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent


def load_env(path: Path | None = None) -> None:
    """.env를 os.environ에 넣는다(이미 있는 값은 덮지 않음)."""
    path = path or REPO_ROOT / ".env"
    if not path.exists():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        m = re.match(r'\s*([A-Za-z_]\w*)\s*=\s*"?([^"\n]*)"?\s*$', line)
        if m and m.group(1) not in os.environ:
            os.environ[m.group(1)] = m.group(2).strip()


@dataclass(frozen=True)
class Settings:
    hk_root: Path
    base_url: str
    key_env: str
    model_extract: str
    model_answer: str
    model_agent: str
    model_rerank: str
    model_ocr: str = "qwen-vl-ocr"

    @property
    def api_key(self) -> str:
        return os.environ[self.key_env]

    @property
    def rerank_url(self) -> str:
        host = re.match(r"(https://[^/]+)", self.base_url).group(1)
        return host + "/api/v1/services/rerank/text-rerank/text-rerank"

    # 데이터 위치
    @property
    def corpus(self) -> Path:
        return self.hk_root / "corpus"

    @property
    def family_docs(self) -> Path:
        return self.hk_root / "family_docs"

    @property
    def ws_dense(self) -> Path:
        return self.hk_root / "ws_dense"

    @property
    def autorag_home(self) -> Path:
        return self.hk_root / ".autorag_home"

    @property
    def manifest(self) -> Path:
        return self.hk_root / "prep" / "manifest.csv"

    @property
    def institutions(self) -> Path:
        return self.hk_root / "data_raw" / "institutions" / "institutions_seoul3.csv"

    @property
    def node_bin(self) -> Path:
        return self.hk_root / "tools" / "node24"

    @property
    def npm_global(self) -> Path:
        return self.hk_root / "tools" / "npm-global"

    @property
    def autorag_pkg(self) -> Path:
        return self.npm_global / "node_modules" / "@autorag" / "librarian" / "dist"

    @property
    def family_mail(self) -> Path:
        return self.hk_root / "family_mail"

    @property
    def ws_mail(self) -> Path:
        return self.hk_root / "ws_mail"

    @property
    def mailcrawl_bin(self) -> Path:
        # .cmd는 Windows Node에서 바로 실행되지 않아(spawn EINVAL) .js 진입점을 준다 → AutoRAG가 node로 실행
        return self.npm_global / "node_modules" / "@nomadamas" / "mailcrawl" / "dist" / "cli" / "index.js"

    @property
    def runs_dir(self) -> Path:
        d = REPO_ROOT / "runs"
        d.mkdir(exist_ok=True)
        return d


def get_settings() -> Settings:
    load_env()
    env = os.environ
    return Settings(
        hk_root=Path(env.get("HK_ROOT", "C:/Users/Jonnior_P/hk")),
        base_url=env["QWEN_BASE_URL"].rstrip("/"),
        key_env=env.get("QWEN_KEY_ENV", "QWEN_EVENT_API_KEY"),
        model_extract=env.get("QWEN_MODEL_EXTRACT", "qwen4-max"),
        model_answer=env.get("QWEN_MODEL_ANSWER", "qwen4-max"),
        model_agent=env.get("QWEN_MODEL_AGENT", "qwen4-max"),
        model_rerank=env.get("QWEN_MODEL_RERANK", "qwen3-rerank"),
        model_ocr=env.get("QWEN_MODEL_OCR", "qwen-vl-ocr"),
    )


def write_autorag_config(s: Settings) -> Path:
    """AutoRAG 설정 파일을 .env 값으로 만든다(색인은 사전 준비한 ws_dense를 씀)."""
    model = {
        "provider": "dashscope",
        "id": s.model_agent,
        "api": "openai-completions",
        "baseUrl": s.base_url,
        "apiKeyEnv": s.key_env,
    }
    cfg = {
        "searchPaths": [s.corpus.as_posix()],
        "workspacePath": s.ws_dense.as_posix(),
        "memoryPath": (s.autorag_home / "memory_app.json").as_posix(),
        "languages": ["ko", "en"],
        "minSync": {
            "enabled": True,
            "autoInstall": True,
            "embedder": {"id": "native:Qwen/Qwen3-Embedding-0.6B", "dimension": 1024},
            "sparse": {"id": "native:nlpai-lab/KURE-Sparse-nano"},
        },
        "jikji": {},
        "dupey": {"enabled": True},
        "excludeExactDuplicates": True,
        "everything": False,
        "filee": {"autoInstall": False},
        "model": model,
        "queryDecomposition": {"model": dict(model)},
        "jev": {"backend": "sllm", "sllm": {"model": dict(model)}},
        "webSearch": {"enabled": False},
        "permissionMode": "readonly",
    }
    path = s.autorag_home / "config_app.json"
    path.write_text(json.dumps(cfg, ensure_ascii=False, indent=2), encoding="utf-8")
    return path


def mail_source_id(persona: str) -> str:
    return f"mail_{persona}"


# 홈페이지에서 RSS 링크를 찾은 기관만(2026-12-10). 중구·강북구·국민연금·건보·복지로는 홈페이지에 RSS 링크 없음.
NEWS_FEEDS = {
    "news_national": [
        ("보건복지부 보도자료", "https://www.mohw.go.kr/rss/board.es?mid=a10503000000&bid=0027"),
        ("보건복지부 공지·공고", "https://www.mohw.go.kr/rss/board.es?mid=a10501010000&bid=0003&cg_code=C01"),
        ("보건복지부 훈령·고시", "https://www.mohw.go.kr/rss/board.es?mid=a10409020000&bid=0026"),
    ],
    "news_dobong": [
        ("도봉구 공지사항", "http://www.dobong.go.kr/WDB_common/rss/bbs.asp?code=10008769"),
        ("도봉구 보도자료", "http://www.dobong.go.kr/WDB_common/rss/bbs.asp?code=10008782"),
    ],
}
NEWS_BY_REGION = {"서울특별시 도봉구": "news_dobong"}


def news_source_ids(region: str | None) -> list[str]:
    ids = ["news_national"]
    if region in NEWS_BY_REGION:
        ids.append(NEWS_BY_REGION[region])
    return ids


def write_mail_config(s: Settings, personas: list[str]) -> Path:
    """메일 연결용 AutoRAG 설정: 가족별 메일 폴더(.eml)를 mailcrawl 데이터 출처로 붙인다.

    복지 문서 검색과 섞이지 않도록 작업 폴더(ws_mail)와 MCP 프로세스를 따로 쓴다.
    """
    empty = s.ws_mail / "empty"
    empty.mkdir(parents=True, exist_ok=True)
    cfg = json.loads((s.autorag_home / "config_app.json").read_text(encoding="utf-8"))
    cfg.update({
        "searchPaths": [empty.as_posix()],
        "workspacePath": s.ws_mail.as_posix(),
        "memoryPath": (s.autorag_home / "memory_mail.json").as_posix(),
        "datasources": {},
    })
    for p in personas:
        folder = s.family_mail / p
        folder.mkdir(parents=True, exist_ok=True)
        cfg["datasources"][mail_source_id(p)] = {
            "type": "mailcrawl",
            "instanceId": p,
            "pollingIntervalMs": 0,
            "connector": {
                "source": "files",
                "paths": [folder.as_posix()],
                "account": p,
                "dataDir": (s.ws_mail / "mailcrawl" / p).as_posix(),
                "binaryPath": s.mailcrawl_bin.as_posix(),
            },
        }
    # 기관 공지 RSS(2026-12-10 확인): 판정 근거가 아니라 "최근 소식"으로만 보여 준다
    for sid, feeds in NEWS_FEEDS.items():
        cfg["datasources"][sid] = {
            "type": "rss",
            "connector": {"feeds": [{"url": u, "category": c} for c, u in feeds], "maxItemsPerFeed": 30},
        }
    path = s.autorag_home / "config_mail.json"
    path.write_text(json.dumps(cfg, ensure_ascii=False, indent=2), encoding="utf-8")
    return path


def autorag_env(s: Settings, config_path: Path) -> dict:
    """AutoRAG(Node) 프로세스용 환경변수."""
    env = dict(os.environ)
    env["PATH"] = f"{s.npm_global};{s.node_bin};" + env.get("PATH", "")
    env["AUTORAG_HOME"] = str(s.autorag_home)
    env["AUTORAG_CONFIG"] = str(config_path)
    env["INL_CACHE_DIR"] = str(s.hk_root / "cache" / "im-not-llm" / "models")
    env["AUTORAG_NO_UPDATE_CHECK"] = "1"
    # 현장 Wi-Fi에서 접속이 0.1~4.4초로 들쭉날쭉 → Node가 주소당 0.25초만 기다리고 포기하던 문제(12-10)
    env["NODE_OPTIONS"] = "--network-family-autoselection-attempt-timeout=5000"
    return env
