# 🎲 AI 게임 마스터 TRPG: 버려진 광산

플레이어가 모험가가 되고, **AI Agent가 게임 마스터(GM)** 가 되어 짧은 던전을 진행하는 텍스트 TRPG입니다.

이 프로젝트의 목표는 "이야기 생성"이 아니라, **Agent가 상황을 판단하고 → 알맞은 Tool을 골라 호출하고 → 그 결과를 이야기에 반영하는 과정**을 보여주는 것입니다.
주사위, 피해, HP 같은 숫자는 모두 Python Tool이 만들고, LLM은 숫자를 지어내지 않습니다. 화면의 **🎲 Agent 실행 로그**에서 매 턴 어떤 Tool이 어떤 입력으로 호출되어 어떤 결과를 냈는지 볼 수 있습니다.

## 실행 화면

> 아래 화면은 가짜 LLM 모드(`USE_FAKE_LLM=true`)로 찍었습니다. 이미지를 클릭하면 크게 볼 수 있습니다.

| 시작 화면 | 게임 화면 (모험 시작 직후) |
|---|---|
| ![시작 화면](docs/screenshots/start.png) | ![게임 화면](docs/screenshots/game.png) |
| 캐릭터 이름 입력, 직업 선택(능력치·시작 아이템 미리보기), 가짜 LLM 모드 안내 | 왼쪽 채팅, 오른쪽 🎲 주사위 패널, 사이드바 캐릭터 시트와 🗺️ 던전 지도. 지도에서는 현재 위치(광산 입구, 노란색 📍)만 바닥 아이템(🎒 1개)이 보이고, 안 가본 방은 회색 점선에 "미탐험"으로만 표시 |

| 이동 후 지도와 실행 로그 | 엔딩 (게임 오버) |
|---|---|
| ![이동 후 화면](docs/screenshots/logs.png) | ![게임 오버](docs/screenshots/ending.png) |
| 횃불을 줍고 갈림길로 이동. 광산 입구는 가본 방(파란색)으로 바뀌고, 갈림길은 현재 위치가 되면서 남은 몬스터(👹 동굴 박쥐 떼)가 드러남. 실행 로그 상단에 현재 단계(⚔️ 전투), Tool 호출 수, LLM 호출 수 | 광산 최심부에서 망령을 공격했지만 자연 1(1+3=4 vs AC 14)로 빗나가고, 반격 피해 7로 HP 0이 되어 게임 오버. 지도에는 지나온 방이 모두 파란색, 실행 로그에 의도 분류(`전투`, 키워드)와 `attack` 호출 |

| 주사위 패널 (전투) |
|---|
| ![주사위 패널](docs/screenshots/dice.png) |
| 도적이 갈림길에서 동굴 박쥐 떼를 공격한 턴. 오른쪽 🎲 주사위 패널에 이번 턴의 굴림이 일어난 순서대로 카드로 쌓임: ⚔️ 공격 카드(d20 **3**, `3 + 3(DEX) = 6 vs AC 11`, 빨간색 ❌ 빗나감) → 🛡️ 몬스터 반격 카드(d20 **14**, `14 + 2(공격 보정) = 16 vs 내 AC 13`). 반격 피해로 HP가 18 → 16. 사이드바 지도에는 현재 위치(갈림길)와 남은 몬스터 👹 표시 |

## 주요 기능

- **LangGraph Agent**: 의도 분류 → GM 판단 ⇄ Tool 실행(반복, 턴당 최대 5회) → 상태 판정 → 서술 → 서술 검증 ([구성도](docs/architecture.md))
- **Tool 9종**: 주사위, 능력치 판정, 캐릭터 조회, HP 변경, 아이템 사용/줍기, 이동, 공격, 둘러보기
- **Streamlit UI**: 왼쪽 채팅 + 오른쪽 주사위 패널, 사이드바 캐릭터 시트(HP 바·능력치·인벤토리·던전 지도·게임 단계), 실행 로그(의도 분류, Tool 이름·입력값·결과, LLM 호출 횟수)
- **SQLite 저장**: 캐릭터, 인벤토리, 몬스터 HP, 방 상태, 게임 단계
- **가짜 LLM 모드**: `USE_FAKE_LLM=true`면 Gemini 없이 실제 Tool 흐름과 화면을 확인할 수 있음
- **LLM 사용량 절약**: 의도 분류는 키워드 규칙을 먼저 쓰고, 애매할 때만 LLM을 사용
- **주사위 패널**: 이번 턴의 모든 굴림(공격·반격·함정·판정·아이템)을 d20 큰 숫자, 계산식, 성공/실패 색, 대성공/대실패, 피해 주사위로 표시하고 최근 기록 10개 유지
- **서술 검증**: GM 서술 속 숫자(d20, 피해, HP)를 Tool 결과와 Python 코드로 비교해서, 틀리면 1번 다시 쓰고 또 틀리면 Tool 결과 요약으로 대체
- **던전 지도**: 사이드바에 방 5개와 연결을 그림으로 표시. 현재 위치 강조, 가본 방/안 가본 방 구분, 잠긴 방 🔒, 남은 몬스터 👹 (안 가본 방의 정보는 숨김)
- **pytest 101건**: 정상/예외 상황, 가짜 LLM으로 Agent 흐름·서술 검증, 주사위 패널·합계 검증, 던전 지도, Streamlit 화면 흐름 ([결과](docs/test_result.md))

## 기술 스택

| 구분 | 사용 기술 |
|---|---|
| LLM | Google Gemini (`gemini-3.8-flash`), `langchain-google-genai` |
| Agent | LangGraph (State, Node, 조건부 Edge, 반복), LangChain tool calling |
| 저장 | SQLite, JSON |
| UI | Streamlit |
| 테스트 | pytest, Streamlit AppTest |

## 설치

Python 3.11 이상이 필요합니다. 아래 명령은 Windows PowerShell 기준입니다.

```powershell
git clone https://github.com/jaehyeon02/A-TRPG.git
cd A-TRPG

python -m venv venv
.\venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
```

> **⚠️ Windows 스마트 앱 컨트롤(Smart App Control)을 쓰는 경우**
> 가상환경 안의 `pytest.exe`, `streamlit.exe` 같은 실행 파일이 차단될 수 있습니다.
> 이 README의 명령처럼 **항상 `python -m pytest`, `python -m streamlit` 형태로 실행**하세요.
>
> `Activate.ps1`이 실행 정책 때문에 막히면, 활성화하지 않고 `.\venv\Scripts\python -m ...`처럼 가상환경의 python을 직접 지정해도 됩니다.

## 환경 변수 설정 (.env)

`.env.example`을 복사해 `.env`를 만들고 값을 채웁니다. `.env`는 `.gitignore`에 들어 있어 GitHub에 올라가지 않습니다.

```powershell
copy .env.example .env
```

| 변수 | 설명 | 기본값 |
|---|---|---|
| `GOOGLE_API_KEY` | Google AI Studio에서 발급한 Gemini API 키 | (필수, 가짜 모드에서는 불필요) |
| `LLM_MODEL` | 사용할 Gemini 모델 | `gemini-3.8-flash` |
| `LLM_TIMEOUT` | LLM 호출 1회 최대 대기 시간(초) | `30` |
| `LLM_MAX_RETRIES` | 네트워크 오류 등 재시도 횟수 (429·503·504는 재시도하지 않음) | `1` |
| `USE_FAKE_LLM` | `true`면 Gemini 대신 가짜 LLM 사용 | `false` |

### 가짜 LLM 모드 (`USE_FAKE_LLM`)

`.env`에서 `USE_FAKE_LLM=true`로 바꾸면 **Gemini를 전혀 호출하지 않습니다.** API 키가 없거나 무료 사용량을 다 썼을 때도 화면과 Tool 흐름을 확인할 수 있습니다.

- 가짜 LLM(`fake_llm.py`)이 입력 키워드와 현재 방 정보를 보고 **진짜 Tool**을 골라 호출합니다. (예: "갈림길로 간다" → `move_to_room`, "공격" → `attack`)
- 주사위, HP, 몬스터 HP는 실제 Tool이 계산하므로, 실행 로그와 캐릭터 시트도 실제 게임처럼 바뀝니다.
- GM 서술은 Tool 결과를 정리한 문장이고, 앞에 `🤖 [가짜 LLM]`이 붙습니다. 시작 화면과 사이드바에도 가짜 모드 표시가 나옵니다.
- 실제 Gemini로 플레이하려면 `USE_FAKE_LLM=false`로 바꾸고 `GOOGLE_API_KEY`를 넣으세요.

## 실행

### Streamlit (웹 화면)

```powershell
python -m streamlit run app.py
```

브라우저에서 http://localhost:8501 이 열립니다.

1. 캐릭터 이름을 입력하고 직업(전사/도적/마법사)을 고른 뒤 **모험 시작**
2. 아래 입력창에 행동을 자유롭게 입력 (예: `주변을 둘러본다`, `횃불을 주워`, `갈림길로 간다`, `박쥐를 공격한다`)
3. 입력하면 단계별 진행 상황(의도 분류 → Tool 실행 → 서술)이 실시간으로 표시되고, 오른쪽 **🎲 주사위** 패널에 이번 턴 굴림과 최근 기록이 나옵니다.
4. 하단 **🎲 Agent 실행 로그**에서 이번 턴의 의도 분류, Tool 이름·입력값·결과, LLM 호출 횟수, 서술 검증 결과(✅ 통과 / 🔁 수정 1회)를 확인
5. 사이드바 **🗺️ 던전 지도**에서 현재 위치와 탐험 상황 확인
6. 사이드바 **🔄 새 게임**으로 DB와 상태 초기화

### 콘솔

```powershell
python agent.py
```

이름과 직업(번호 또는 이름)을 입력하면 시작합니다. 턴마다 진행 상황과 실행 로그(의도 분류, Tool 호출, 이벤트, LLM 호출 횟수, phase)가 출력됩니다. `quit`로 종료합니다.

### 테스트

```powershell
python -m pytest -v
```

테스트는 실제 Gemini를 호출하지 않습니다. 가짜 LLM과 임시 DB만 쓰고, 주사위 값은 고정합니다. 결과는 [docs/test_result.md](docs/test_result.md)에 정리되어 있습니다.

## 게임 규칙

- **판정**: `1d20 + 능력치 보정 ≥ 난이도(DC)`이면 성공
- **대성공/대실패**: 주사위 눈이 **자연 20이면 무조건 성공·명중**, **자연 1이면 무조건 실패·빗나감** (능력치 판정, 공격, 몬스터 반격, 함정 모두 적용)
- **능력치**: 힘(STR), 민첩(DEX), 지능(INT)
- **공격**: `1d20 + 직업 공격 능력치 ≥ 몬스터 AC`이면 명중, 데미지는 주사위 + 보너스 (예: 전사 `1d8+3`). 살아남은 몬스터는 반격합니다 (`1d20 + 공격 보정 ≥ 10 + DEX`).
- **HP 0**: 게임 오버
- **전투**: 턴제, 최대 10턴. 넘기면 몬스터가 도망칩니다. **보스가 도망치면 미션 실패**입니다.
- **이동 제한**: 살아 있는 몬스터가 있으면 이동과 아이템 줍기가 막힙니다. 쓰러뜨리거나 연막탄으로 도망쳐야 합니다.

| 직업 | HP | STR | DEX | INT | 공격 | 시작 아이템 |
|---|---|---|---|---|---|---|
| 전사 | 24 | +3 | +1 | -1 | STR, 1d8+3 | 치유 물약 x2, 횃불 |
| 도적 | 18 | +0 | +3 | +1 | DEX, 1d6+3 | 치유 물약, 밧줄, 연막탄 |
| 마법사 | 14 | -1 | +1 | +3 | INT, 1d10+1 | 치유 물약, 화염병 x2 |

### 던전 지도: 버려진 광산

```
광산 입구 ── 갱도 갈림길 ── 광부 숙소
 (횃불)       (박쥐 떼)     (고블린 광부, 치유 물약, 🔑 녹슨 열쇠)
                  │
              무너진 갱도 ── 🔒 광산 최심부
            (해골 병사,        (보스: 광산의 망령)
             낙석 함정,
             고급 치유 물약)
```

보스 방은 **녹슨 열쇠**가 있어야 들어갈 수 있습니다.

## 프로젝트 구조

```
A-TRPG/
├── app.py               # Streamlit UI
├── agent.py             # LangGraph Agent, 상태 판정, 콘솔 플레이
├── tools.py             # GM이 호출하는 Tool 9종
├── db.py                # SQLite 초기화 및 CRUD
├── config.py            # .env 로드, 경로·게임 상수, LLM 생성
├── verify.py            # 서술 숫자 검증, Tool 결과 요약 문장
├── dice.py              # 주사위 패널용 굴림 추출·표시 (순수 함수)
├── dungeon_map.py       # 사이드바 던전 지도 데이터·Graphviz DOT 생성
├── fake_llm.py          # 가짜 LLM (USE_FAKE_LLM=true)
├── prompts/
│   ├── system_prompt.txt    # gm_agent: GM 역할, Tool 사용 규칙
│   ├── classify_prompt.txt  # classify_intent: 의도 분류 (애매할 때만)
│   └── narrate_prompt.txt   # narrate: 서술 규칙
├── data/
│   ├── scenario.json        # 방 5개
│   ├── monsters.json        # 몬스터 4종
│   ├── items.json           # 아이템 7종
│   ├── classes.json         # 직업 3종
│   └── intent_keywords.json # 의도 분류 키워드 규칙
├── tests/
│   ├── conftest.py          # 임시 DB, 주사위 고정, 실제 LLM 차단
│   ├── test_tools.py
│   ├── test_agent.py
│   ├── test_app.py
│   ├── test_dice.py
│   ├── test_map.py
│   └── test_verify.py
├── docs/
│   ├── architecture.md      # Mermaid 구성도
│   ├── test_result.md       # 테스트 결과
│   └── screenshots/         # 실행 화면 캡처
├── .env.example
├── .gitignore
├── pytest.ini
└── requirements.txt
```

## 문제 해결

| 증상 | 해결 |
|---|---|
| `pytest`/`streamlit` 명령이 차단됨 | 스마트 앱 컨트롤 때문입니다. `python -m pytest`, `python -m streamlit run app.py`로 실행하세요. |
| `⚠️ 사용량 한도 초과, 잠시 후 다시 시도하세요.` | Gemini 무료 사용량(429)을 다 썼습니다. 기다리거나 `USE_FAKE_LLM=true`로 화면을 확인하세요. |
| `⚠️ Gemini 서버가 바쁩니다.` | 503/504 또는 30초 시간 초과입니다. 잠시 후 같은 행동을 다시 입력하세요. 게임 상태는 유지됩니다. |
| `.env에 GOOGLE_API_KEY 값이 없습니다` | `.env`에 키를 넣거나 `USE_FAKE_LLM=true`로 설정하세요. |
| 모델 404 (`no longer available`) | `.env`의 `LLM_MODEL`을 AI Studio에서 사용할 수 있는 모델로 바꾸세요. |

## 한계와 개선 아이디어

- 시나리오가 방 5개짜리 하나뿐이고, 몬스터는 방마다 1마리입니다.
- 캐릭터는 한 명이고 저장 슬롯이 없습니다. "새 게임"을 누르면 이전 진행이 지워집니다.
- 키워드 규칙은 단순한 부분 문자열 비교라서, 표현이 특이하면 LLM 분류로 넘어갑니다.
- 개선 아이디어: 시나리오 여러 개, 경험치와 레벨, 저장/불러오기, LangGraph 체크포인터로 대화 이어 하기
