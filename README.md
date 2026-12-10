# 부모님 서류함 복지 사서

부모님 앞으로 온 서류를 먼저 읽고, **공식 문서 원문을 근거로** 부모님이 받을 수 있는 복지를 찾아 주는 RAG 서비스입니다.
자녀가 부모님 서류를 서류함에 넣고 물으면, **빠르게 1차 답**을 보여 준 뒤 **AutoRAG Agent가 근거를 더 찾아 답을 확인·수정**합니다.

- 데모 영상(2분 47초): [Google Drive](https://drive.google.com/file/d/1g3eoQ7vHStR9_DJAJ4wWck50rgG5039a/view?usp=sharing)
- 트랙: 자유 아이디어 · 개인 참가
- 심사용 바로가기: [Qwen API·AutoRAG Agent 호출 위치](#3-qwen-api와-autorag-agent-호출-위치)

---

## 1. 해결할 문제
- 자격이 있는데도 기초연금을 받지 못하는 노인이 약 **175만 명**(선정기준액 이하 약 830만 명 중, 2024년 기준)입니다. 원인으로는 신청해야 받는 구조와 이해하기 어려운 기준이 꼽힙니다. (국민연금연구원 연구, 2026-06 보도)
- 찾아봐야 할 제도는 중앙부처 461건, 지자체 4,838건입니다. 같은 이름의 사업도 **구마다, 해마다 조건과 금액이 다릅니다.** (공공데이터포털 복지서비스 목록, 2026-12-06 수집)
- 부모님 서류(기초연금 결정 통지서, 장기요양 인정서, 퇴원 안내문 등)는 대개 **자녀가 대신 보관하고 읽습니다.**

**대상 사용자**: 65세 이상 부모님·조부모님의 복지를 대신 챙기는 30\~40대 자녀.
**하는 일**: ① 부모님 서류에서 나이·거주지·수급 여부·등급 같은 조건을 읽고 → ② 그 구·그 연도의 공식 문서에서 근거를 찾아 → ③ 제도마다 **가능 / 불가 / 확인 필요**를 이유와 원문 인용으로 보여 주고 → ④ 어디서 신청하는지(기관·전화·기준일)까지 알려 줍니다.

## 2. 동작 방식
```
부모님 서류함(가족 폴더)           메일함                     기관 공지
  글 서류 + 사진 서류               (AutoRAG 메일 연결,        (AutoRAG RSS 연결,
  └ 사진은 qwen-vl-ocr로 글자 읽기    mailcrawl)                 보건복지부·도봉구)
      │                                │                          │
      ▼                                ▼                          │
Qwen ① 질문 정리 (서류+관련 메일에서 사실·지역·시점 추출, JSON)   │ (판정 근거로는 쓰지 않고
      │                                                           │  "최근 기관 공지"로만 표시)
      │
      ▼
AutoRAG 검색 (MCP, 하이브리드: dense + sparse + BM25) ──► 지역 필터(시·도+구) ──► qwen3-rerank
      │
      ▼
Qwen ④ 1차 답 (가능/불가/확인 필요 카드 + 원문 인용)   ← 약 20~30초
      │
      ▼ (자동으로 이어서)
AutoRAG Agent 검증 (autorag search --mode local, 스트림)
      ├─ preliminary: Agent의 빠른 1차 확인
      ├─ revision: ✓ 확인 / ✎ 수정(이유+출처) / ✕ 철회
      └─ final: 검증 완료                                 ← 약 2~3분
      │
      ▼
신청 준비 카드 (신청처·도움 기관 표 조회, 기준일 표시)
```

## 3. Qwen API와 AutoRAG Agent 호출 위치
질문 하나를 보내면 아래 순서로 호출됩니다. 화면의 단계 표시(⑤ 문구)로 영상에서도 호출 장면을 확인할 수 있습니다.

### 질문 하나의 흐름
| 순서 | 호출 | 무엇을 | 코드 | 화면에 보이는 문구 |
|---|---|---|---|---|
| 1 | **Qwen API** `qwen-vl-ocr` | 서류함의 사진 서류(카톡 사진 등) 글자 읽기 (처음 한 번, 결과 저장) | `core/vision.py` `ocr_image()` | 📷 사진 서류를 Qwen `qwen-vl-ocr`로 읽는 중 / ✅ Qwen API 호출 `qwen-vl-ocr` |
| 2 | **AutoRAG** MCP `autorag.search` | 이 가족 메일만 검색(`datasourceIds` = mailcrawl 연결) | `core/pipeline.py` `mail_search()` → `core/mcp_client.py` `search()` | ✅ AutoRAG 메일 연결 검색(mailcrawl) |
| 3 | **Qwen API** `qwen4-max` | 질문 정리: 서류·메일에서 사실·지역·시점 추출(JSON) | `core/pipeline.py` `Pipeline.run()` → `core/qwen.py` `chat_json()` | ✅ Qwen API 호출 `qwen4-max` — 질문 정리 |
| 4 | **AutoRAG** MCP `autorag.search`, `autorag.grep` | 공식 문서 하이브리드 검색(dense + sparse + BM25), 시행일 등 정확 검색 | `core/pipeline.py` `Pipeline.run()` → `core/mcp_client.py` `search()`·`grep()` | ✅ AutoRAG 검색(MCP) |
| 5 | **Qwen API** `qwen3-rerank` | 검색 결과 재정렬 | `core/qwen.py` `rerank()` | ✅ Qwen API 호출 `qwen3-rerank` — 재정렬 |
| 6 | **Qwen API** `qwen4-max` (스트리밍) | 1차 답: 제도별 판정·이유·원문 인용(JSON) | `core/qwen.py` `chat_json_stream()` | ✅ Qwen API 호출 `qwen4-max` — 답변 작성 |
| 7 | **AutoRAG Agent** | 1차 답 뒤 자동 실행. 근거를 더 찾아 1차 답을 확인·수정·보강 | `core/agent.py` `AgentRun` (`autorag search "<질문 + 서류 사실>" --mode local --json` 스트림), 화면 `app.py` `agent_panel()` | 🔎 AutoRAG Agent 검증 · AutoRAG Agent 호출 · @autorag/librarian 2.16.3 · Agent 두뇌 모델 `qwen4-max` |

- **AutoRAG Agent의 두뇌 모델도 제공 Qwen API**입니다: `core/settings.py` `write_autorag_config()`가 AutoRAG 설정의 `model`·`queryDecomposition`·`jev`를 `qwen4-max` + 제공 API 주소로 씁니다.
- Agent는 1차 확인(`preliminary`) → 수정(`revision`: ✓ 확인 / ✎ 수정 / ＋ 보강 / ✕ 철회, 이유와 출처 포함) → 최종 답 순서로 화면에 나타납니다. MCP `autorag.ask`는 최종 답만 돌려주므로 중간 과정을 보여 주려고 CLI 스트림을 읽습니다.
- 사용 버전: **@autorag/librarian 2.16.3** (AutoRAG 2.x). 1.x는 쓰지 않습니다.

### 그 밖의 호출
| 호출 | 무엇을 | 코드 |
|---|---|---|
| **Qwen API** `qwen4-max` | 가족 카드: 서류에서 이름·나이·상황·지역 자동 정리(서류가 바뀔 때만) | `core/profile.py` `build()` |
| **Qwen API** `qwen4-max` | 답(1차 답·Agent 글)에 섞인 한자 단어를 한국어로(한자가 있을 때만) | `core/langfix.py` `fix()` |
| **AutoRAG** MCP `autorag.search` (rss 연결) | 보건복지부·도봉구 RSS에서 질문과 관련된 최근 공지(판정 근거로는 쓰지 않음). 화면: ✅ AutoRAG 기관 공지 RSS 검색 | `core/pipeline.py` `news_search()` |
| **AutoRAG** CLI `autorag refresh` | "새 메일 반영하기": 메일 연결 다시 색인 | `core/mailbox.py` `refresh()` |
| **AutoRAG** CLI `autorag lite refresh` | 공식 문서·지역 기관 자료 색인(새 파일만 증분) | 사전 준비, 명령만 사용 |

메일·RSS는 복지 문서 검색과 섞이지 않도록 별도 AutoRAG 작업 공간(`ws_mail`)과 MCP 프로세스로 돌립니다.
모든 Qwen 호출은 대회 제공 API 키(`.env`의 `QWEN_EVENT_API_KEY`)와 주소로 나가며, 429·5xx에는 다시 시도합니다(`core/qwen.py`).

영상 **1:24**부터 AutoRAG Agent 호출 장면(실행 명령, AutoRAG 버전, Agent 두뇌 모델, Agent 빠른 1차 확인)을 볼 수 있습니다. 질문 정리·검색·재정렬·답변의 Qwen API 호출은 0:20~1:04의 단계 표시에 나옵니다.

## 4. 사용 모델과 용도
| 모델 | 용도 | 호출 방식 |
|---|---|---|
| qwen4-max | ① 질문 정리: 서류·질문에서 사실·지역·시점 추출 (JSON, 생각 끔) | 제공 Qwen API |
| qwen4-max | ④ 답변: 제도별 판정·이유·인용 (JSON, 생각 끔, 스트리밍) | 제공 Qwen API |
| qwen3-rerank | 검색 결과 재정렬 | 제공 Qwen API |
| qwen-vl-ocr | 사진 서류(카톡으로 받은 접수증 등)를 글자로 읽기, 결과 저장해 다시 안 부름 | 제공 Qwen API |
| qwen4-max | 가족 카드: 서류에서 이름·나이·지금 상황·지역 자동 정리(서류가 바뀔 때만) | 제공 Qwen API |
| qwen4-max | 답에 섞인 한자 단어를 한국어로 고치기(한자가 있을 때만 1회) | 제공 Qwen API |
| qwen4-max | AutoRAG Agent의 두뇌·질문 분해·판단 모델 | 제공 Qwen API (AutoRAG 설정) |
| Qwen3-Embedding (로컬) | dense 색인·검색 임베딩 | AutoRAG 로컬 임베딩 서버 |
| KURE-Sparse (로컬) | sparse 색인·검색 | AutoRAG 로컬 임베딩 서버 |

## 5. 데이터
| 구분 | 내용 | 비고 |
|---|---|---|
| 공식 문서 | 보건복지부 사업안내·고시·보도자료 등 7개 + 공공데이터포털 복지서비스 상세 246개 | 출처·SHA-256은 `prep/manifest.csv` |
| 지역 기관 자료 | 서울 중구·도봉구·강북구 노인복지관 프로그램 등 7개 | 답에서는 "추가로 도움받을 곳"으로만 사용, 확인일 표시 |
| 신청·도움 기관 표 | 33행 (강북 자치회관 17, 노인돌봄 수행기관 10, 도봉 어르신복지관 5, 기타) | 공공데이터포털 파일, 기준일 열 포함 |
| 부모님 서류 | **가상 인물 3가족**의 가상 서류·사진·메일 (실제 개인정보 없음) | 할머니(강북), 어머니(중구), 아버지(도봉). 사용자는 "누구 서류함인지" 한 단어만 정하고, 카드의 이름·나이·상황·지역은 서류에서 자동 정리 |

원문 파일과 색인은 저장소에 넣지 않았습니다(용량·이용 조건). `prep/manifest.csv`의 링크로 받을 수 있습니다.
공공누리 자료는 화면의 "원문 보기"마다 출처와 유형을 표시합니다.

## 6. 믿을 수 있게 만든 장치
- **근거 없는 답 금지**: 판정마다 문서 이름·쪽·시행일을 붙이고, 원문과 인용·숫자를 코드로 대조합니다.
- **지역 섞임 방지**: 시·도와 구를 함께 비교합니다. (구 이름만 비교하면 부산 중구 자료가 서울 중구 답에 섞이는 것을 사전 시험에서 확인)
- **모르면 모른다고**: 자료가 없으면 다른 구 사업을 가져오지 않고 "자료 없음 + 문의처(주민센터·129)"를 보여 줍니다.
- **연도 구분**: 2026년 값을 2027년 값처럼 말하지 않습니다.
- **기준일 표시**: 기관 정보는 기준일과 "현재 담당 여부 확인 필요"를 함께 보여 줍니다.
- **한국어 답**: 답에 한자 단어가 섞이면 한 번 더 고칩니다(예: 记载→기재).
- **끊김 대비**: Qwen 호출은 429·5xx에 재시도, 사진 하나를 못 읽어도 서류함은 계속 보이고, 오류 시 안내 문구를 보여 줍니다.

### 정보 갱신 방식
| 자료 | 방법 | 코드 |
|---|---|---|
| 기관 공지(보건복지부·도봉구) | RSS를 AutoRAG가 받아 색인 | `NEWS_FEEDS` |
| 공공데이터포털 복지서비스 | 목록만 매번 받고, 바뀐 것(지자체는 `lastModYmd`, 중앙부처는 새 항목 + 오래된 순 재확인)만 상세 조회 → 내용이 같으면 파일을 건드리지 않아 재색인 없음. 상세 조회 하루 한도(100) 안에서 동작 | `scripts/refresh_datagokr.py` |
| 민간 기관(복지관) 페이지 | 출처 페이지 글자를 해시로 비교해 "바뀜/그대로/직접 확인 필요/확인일 오래됨" 보고. 자동 접속을 막는 사이트(2곳)는 우회하지 않고 사람이 확인 | `scripts/check_private_pages.py` |

## 7. 결과
모두 대회 당일(12-10) 이 PC에서 측정한 값입니다.

| 항목 | 값 |
|---|---|
| 검색 1번 (AutoRAG MCP, 하이브리드) | 중앙값 1.39초, 최대 1.65초 (평가 질문 20개, 임베딩 서버 켠 상태) |
| 1차 답까지 | 중앙값 21초, 90%가 31초 이내 (평가 53문항) |
| AutoRAG Agent 검증 완료까지 | 중앙값 112초, 최대 162초. Agent 첫 확인은 중앙값 40초 (report 18문항) |
| Agent 수정 | 18문항 중 12문항에서 수정·보강 22건 |
| 정답 근거 문서 검색 | 답 있는 43문항 중 73% (재정렬 후 고른 자료 안에 정답 문서) |
| 평가셋 결과 | 아래 "평가" 참고 |
| 새 메일 반영 | 메일 1통 넣고 AutoRAG refresh 31초 → 바로 검색됨 (지운 메일 반영 19초) |

### 평가 (12-10 당일, `scripts/eval_run.py`)
평가셋 `prep/eval/eval_v2.jsonl` 53문항(일반 25·가상 인물 8·함정 20). `report` 18문항은 프롬프트 조정에 쓰지 않은 결과 보고용입니다.
코드로 확인되는 지표만 계산했습니다(Qwen 심판·사람 검수는 하지 않음).

| 지표 | 1차 답 (53문항) | 1차 답 (report 18) | AutoRAG Agent (report 18, 1회) |
|---|---|---|---|
| 질문 종류(복지/서비스 소개/범위 밖) 구분 | 98% | 100% | — |
| 답할지/모른다고 할지 | 84% | 83% | 답 없는 4문항 중 3개에서 "자료에 없음" |
| 꼭 들어가야 할 값(금액·기한 등) 포함 | 81% (35/43) | 79% (11/14) | **100% (14/14)** |
| 판정(가능/불가/추가 정보 필요) 일치 | 79% (11/14) | 1/1 | — |
| 정답 근거 문서를 검색 결과에 포함(파일 단위) | 73% | 79% | — |
| 다른 구·구버전 문서 검색 | 0% | 0% | — |
| 함정 값(다른 연도·구버전 금액) 언급 | 38% | 50% (2/4) | 75% (3/4) |
| 끝까지 완료 / 시간 중앙값 | 53/53, 21초 | 18/18, 19초 | 18/18, 112초 (최대 162초) |

- **Agent가 1차 답을 보완**: report에서 1차 답이 놓친 값 3개를 Agent 답은 모두 포함했습니다. 1차 답은 빠르게, Agent는 늦지만 더 정확하게 — 두 단계로 나눈 이유입니다.
- **함정 값 언급**: "2027년 금액" 같은 질문에 "확인되지 않습니다"라고 답하면서 "참고로 2026년은 …"을 덧붙인 경우도 노출로 셌습니다(엄격 기준).
- **평가로 찾아 고친 것**: ① 모델이 답 JSON을 `[{"text": "<JSON>"}]`처럼 한 번 더 감싸거나 제도 목록만 보내는 경우가 53문항 중 22건 → 감싼 것을 풀고, 안 되면 형식을 다시 요청(고친 뒤 22건 모두 정상). ② 제도가 많으면 3천 토큰에서 JSON이 잘림(6건) → 5천으로. ③ 문의처를 글이 아닌 객체로 줄 때 오류(1건) → 글로 변환.
- "자료가 부족할 수 있어요" 경고 기준: dev에서 답 있는 문항의 검색 1등 점수 최저 0.68, 답 없는 문항 0.58\~0.74로 점수만으로는 잘 갈리지 않아 0.6 미만일 때만 경고합니다. 답할지 여부는 답변 모델의 "확인되지 않습니다" 판단에 맡깁니다.
- 한계: 53문항이라 신뢰구간이 넓고(±13%p 안팎), Agent는 1회씩만 돌렸습니다(같은 문항 3회 반복은 시간상 생략).

## 8. 실행 방법
Windows 기준입니다. 모든 데이터·도구는 `HK_ROOT` 폴더(예: `C:\Users\<사용자>\hk`) 아래에 둡니다. PowerShell에서 저장소 폴더 기준으로 실행합니다.

**1. 도구 설치**: Python 3.10+, Node 24(`$HK_ROOT\tools\node24`에 압축 해제), AutoRAG 2.16.3와 mailcrawl
```powershell
$env:HK_ROOT = "C:\Users\<사용자>\hk"
$env:PATH = "$env:HK_ROOT\tools\node24;$env:PATH"   # 이후 명령도 모두 이 창에서
& "$env:HK_ROOT\tools\node24\npm.cmd" i -g --prefix "$env:HK_ROOT\tools\npm-global" @autorag/librarian@2.16.3 @nomadamas/mailcrawl
python -m venv .venv
.venv\Scripts\python.exe -m pip install -r requirements.txt
```

**2. `.env` 만들기**: `.env.example`을 복사해 `QWEN_EVENT_API_KEY`(대회 제공 키), `QWEN_BASE_URL`, `HK_ROOT`를 채웁니다. 키는 저장소에 올리지 않습니다.

**3. 데이터 놓기**
```powershell
Copy-Item -Recurse sample_data\family_docs "$env:HK_ROOT\family_docs"   # 가상 가족 3명의 서류함
Copy-Item -Recurse sample_data\family_mail "$env:HK_ROOT\family_mail"   # 가상 병원 메일
```
공식 문서는 `prep/manifest.csv`의 `source_url`에서 받아 `$env:HK_ROOT\corpus\`에 `file` 이름으로 저장합니다(`sha256`으로 확인).

**4. 공식 문서 색인** (처음 한 번, AutoRAG가 임베딩 모델을 받으므로 수 분 걸림)
```powershell
.venv\Scripts\python.exe -c "from core.settings import get_settings, write_autorag_config; print(write_autorag_config(get_settings()))"
$env:AUTORAG_HOME = "$env:HK_ROOT\.autorag_home"; $env:AUTORAG_CONFIG = "$env:AUTORAG_HOME\config_app.json"
& "$env:HK_ROOT\tools\npm-global\autorag.cmd" lite refresh --json
```

**5. 임베딩 서버 2개 켜기** (창 2개, 켜 두면 검색 1번이 약 1.4초)
```powershell
cd "$env:HK_ROOT\ws_dense\.autorag\minsync"; ..\bin\minsync.exe serve --idle-timeout 0
cd "$env:HK_ROOT\ws_dense\.autorag\minsync"; ..\bin\minsync.exe serve --sparse --idle-timeout 0
```

**6. 앱 실행**: `.venv\Scripts\python.exe -m streamlit run app.py` → http://localhost:8501
- 처음 열면 사진 서류를 Qwen으로 읽고 가족 카드를 만듭니다(약 20초).
- 어머니 서류함의 메일은 사이드바 **새 메일 반영하기**를 한 번 누르면 AutoRAG에 색인됩니다.

**터미널에서 엔진만 시험**
```powershell
.venv\Scripts\python.exe try_question.py persona_c_gangbuk "할머니가 올해 100세가 되셨는데 강북구에서 받을 수 있는 지원이 뭐예요?"
```
**평가**: `.venv\Scripts\python.exe scripts\eval_run.py --split all --workers 3 --agent report` (평가셋 `prep/eval/eval_v2.jsonl`, 결과는 `runs/eval_*/summary.md`)

당일 확인한 범위: 새로 clone한 저장소 + 새 가상환경에서 `pip install`과 `try_question.py`(이 PC의 색인 사용) 실행. 4단계 색인을 빈 폴더에서 처음부터 다시 만드는 과정은 당일 다시 해 보지 못했습니다(사전 준비 때 같은 설정으로 색인).

## 9. 사전 준비와 당일 작업
대회 규정(서비스 코드 외 사전 준비 허용)에 따라 나눴습니다.
- **사전 준비 (12-10 이전)**: 기획·설계 문서, 공식 문서 수집과 출처 기록, 평가셋, 색인·임베딩 생성, 개발 환경 설치. 서비스 코드는 작성하지 않음.
- **당일 (13:00 이후, 커밋 기록 참고)**: 앱·파이프라인·화면 코드 전부.

## 10. 한계와 다음 단계
- 판정은 공식 문서 기준 **안내**이며 최종 선정은 주민센터·담당 기관이 합니다.
- 현재 서울 3개 구(중구·도봉구·강북구)만 지역 자료가 있습니다.
- 사진·메일은 폴더에 넣는 방식으로 시연합니다. 카카오톡 직접 연결(예: macOS 전용 katok CLI)은 Windows에서 쓸 수 없어 다음 단계로 남겼습니다.
- 다음 단계: 갱신 스크립트 정기 실행, 카카오톡·클라우드 폴더 자동 수집, 더 많은 지역, 가족 선택 화면 고도화(아바타 등), 서비스 운영 시 서버 계층 분리.

## 11. 출처
- 보건복지부·공공데이터포털 자료: 공공누리 유형별 이용 조건 표시 (`prep/manifest.csv`)
- 지역 기관 정보: 각 기관 홈페이지, 확인일 표시
- 라이선스: 이 저장소의 코드는 [MIT](LICENSE). 보건복지부·공공데이터포털 원문은 저장소에 넣지 않았고 각 자료의 공공누리 이용 조건을 따릅니다. 서류함의 인물·서류·메일은 모두 가상입니다.
