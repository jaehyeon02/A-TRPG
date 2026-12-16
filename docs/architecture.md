# 아키텍처

AI 게임 마스터(GM)가 플레이어 입력을 보고 **상황을 판단 → Tool을 골라 호출 → 결과를 이야기에 반영**하는 구조입니다.
숫자(주사위, 피해, HP)는 모두 Python Tool이 만들고, LLM은 어떤 Tool을 부를지 고르고 결과를 서술만 합니다.

## 1. 전체 구성도

```mermaid
flowchart LR
    User([플레이어])

    subgraph UI["UI"]
        App["app.py<br/>Streamlit"]
        Console["agent.py main()<br/>콘솔"]
    end

    subgraph Agent["agent.py (LangGraph)"]
        Graph["StateGraph<br/>classify → gm ⇄ tool → check → narrate"]
    end

    subgraph LLM["LLM (config.get_llm)"]
        Gemini["Gemini<br/>gemini-3.8-flash"]
        Fake["fake_llm.py<br/>USE_FAKE_LLM=true"]
    end

    Tools["tools.py<br/>Tool 9종"]
    DB[("SQLite<br/>game.db")]
    JSON[/"data/*.json<br/>시나리오·몬스터·아이템·직업·키워드"/]
    Prompts[/"prompts/*.txt"/]

    User --> App & Console
    App & Console --> Graph
    Graph -- "bind_tools / invoke" --> Gemini
    Graph -. "가짜 모드" .-> Fake
    Graph -- "Tool 실행" --> Tools
    Graph --> Prompts
    Tools --> DB
    Tools --> JSON
    Graph -- "check_state" --> DB
```

| 파일 | 역할 |
|---|---|
| `app.py` | Streamlit 화면: 시작 화면, 채팅, 캐릭터 시트, 실행 로그 |
| `agent.py` | LangGraph 그래프, 상태 판정(`evaluate_state`), LLM 오류 처리, 콘솔 플레이 |
| `tools.py` | GM이 호출하는 Tool 9종. 모든 랜덤 값 생성, 결과는 항상 dict |
| `db.py` | SQLite 테이블 생성과 CRUD, JSON 로드 |
| `config.py` | `.env` 로드, 경로·게임 상수, `get_llm()`, `get_text()` |
| `fake_llm.py` | API 없이 Tool 흐름을 확인하는 데모용 가짜 LLM |

## 2. LangGraph 흐름 (한 턴)

```mermaid
flowchart TD
    START([START]) --> classify["classify_intent<br/>키워드 규칙 → 애매하면 LLM"]
    classify -- "잘못된 입력<br/>(치트·시나리오 밖)" --> narrate
    classify -- "이동·조사·전투·아이템·대화" --> gm["gm_agent<br/>시스템 프롬프트 + Tool 바인딩 LLM"]
    gm -- "tool_calls 있음<br/>(턴당 최대 5회)" --> tool["tool_node<br/>Tool 실행 + 로그 기록"]
    tool -- "결과를 보고 다시 판단 (반복)" --> gm
    gm -- "tool_calls 없음" --> check["check_state<br/>HP · 몬스터 · 전투 턴 → phase 갱신"]
    check -- "game_over / victory" --> ending["game_end<br/>엔딩 서술"]
    check -- "exploration / combat" --> narrate["narrate<br/>Tool 결과 기반 GM 서술"]
    narrate --> END([END])
    ending --> END
```

- **조건 분기**: `route_after_classify`, `route_after_gm`, `route_after_check`
- **반복**: `gm_agent → tool_node → gm_agent`. `tool_rounds`가 `MAX_TOOL_CALLS_PER_TURN`(5)에 도달하면 gm_agent는 Tool 없는 LLM으로 마무리해서 처리 안 된 Tool 호출이 남지 않게 합니다.

### State

| 필드 | 설명 |
|---|---|
| `messages` | 대화 기록 (`add_messages`로 누적). Tool 호출/결과 메시지 포함 |
| `phase` | `exploration` / `combat` / `game_over` / `victory` |
| `current_room` | 현재 방 ID |
| `combat_turn` | 전투 턴 수 (최대 10) |
| `tool_logs` | 이번 턴의 의도 분류 + Tool 호출 기록 (UI 실행 로그에 표시) |
| `intent` | 이번 턴 의도 분류 결과 |
| `tool_rounds` | 이번 턴 Tool 반복 횟수 |
| `events` | check_state가 발견한 사건 (전투 시작, 처치, 도주, 엔딩) |
| `llm_calls` | 이번 턴 LLM 호출 횟수 |

## 3. 한 턴의 시퀀스 예시: "박쥐를 공격한다"

```mermaid
sequenceDiagram
    actor P as 플레이어
    participant UI as app.py
    participant G as LangGraph
    participant L as Gemini
    participant T as tools.py
    participant D as SQLite

    P->>UI: "박쥐를 공격한다"
    UI->>G: run_turn()
    G->>G: classify_intent: 키워드 "공격" → 전투 (LLM 호출 없음)
    G->>L: gm_agent (시스템 프롬프트 + 상황 + 기록)
    L-->>G: tool_call attack(target="박쥐")
    G->>T: tool_node: attack
    T->>T: d20 + 보정 vs AC, 데미지 주사위, 반격
    T->>D: 몬스터 HP / 플레이어 HP 저장
    T-->>G: {"hit": true, "damage": 8, ...}
    G->>L: gm_agent (Tool 결과 확인)
    L-->>G: 요약 (tool_call 없음)
    G->>D: check_state: 몬스터 HP 0 → exploration
    G->>L: narrate (Tool 기록 + 이벤트)
    L-->>G: GM 서술 2~5문장
    G-->>UI: 새 State (messages, tool_logs, phase ...)
    UI-->>P: 채팅 + 캐릭터 시트 + 실행 로그
```

## 4. 게임 단계(phase) 전이

```mermaid
stateDiagram-v2
    [*] --> exploration: 모험 시작
    exploration --> combat: 살아 있는 몬스터가 있는 방에 들어감
    combat --> exploration: 몬스터 처치
    combat --> exploration: 10턴 경과, 일반 몬스터 도주
    combat --> exploration: 연막탄으로 도망
    combat --> victory: 보스 처치
    combat --> game_over: 10턴 경과, 보스 도주 (미션 실패)
    exploration --> game_over: HP 0 (함정 등)
    combat --> game_over: HP 0
    victory --> [*]
    game_over --> [*]
```

## 5. Tool 목록

| Tool | 입력 | 하는 일 | 실패(거절) 예시 |
|---|---|---|---|
| `roll_dice` | `expression` | `1d20+3`, `2d6` 같은 식을 굴림 | 잘못된 식, 개수/면 수 범위 밖 |
| `skill_check` | `stat`, `dc` | 1d20 + 능력치 보정 ≥ DC 판정 | 없는 능력치, DC 범위 밖 |
| `get_character` | 없음 | HP, 능력치, 인벤토리, 위치, phase 조회 | 캐릭터 없음 |
| `update_hp` | `amount` | HP 증감 (0 ~ 최대 HP로 제한) | 정수 아님 |
| `use_item` | `item_name` | 회복 / 화염병 피해 / 연막탄 도주 / 도구 사용 | 인벤토리에 없음, 대상 몬스터 없음 |
| `move_to_room` | `room_id` | 연결된 방으로 이동, 첫 방문 함정 DEX 판정 | 연결 안 됨, 전투 중, 잠긴 문 |
| `attack` | `target` | 명중 판정 + 데미지(주사위 + 보너스) + 몬스터 반격 | 몬스터 없음, 다른 대상 |
| `pick_up_item` | `item_name` | 바닥 아이템 줍기 | 방에 없음, 몬스터가 막음 |
| `look_around` | 없음 | 방 설명, 출구, 몬스터, 바닥 아이템 | 캐릭터 없음 |

모든 Tool은 `safe_tool`로 감싸서, 예외가 나도 `{"success": false, "error": "..."}` 형태로 반환합니다.

## 6. LLM 사용량과 오류 처리

- **의도 분류**: `data/intent_keywords.json` 키워드로 먼저 분류하고, 의도가 0개 또는 2개 이상 걸릴 때만 LLM을 씁니다. 치트 키워드가 있으면 바로 "잘못된 입력"입니다.
- **턴당 LLM 호출**: 일반적인 턴은 3회(gm_agent 2 + narrate 1), 치트 거절은 1회입니다. 실행 로그에 횟수가 표시됩니다.
- **`call_llm()`**: 429는 "사용량 한도 초과", 503/504와 시간 초과는 "서버가 바쁩니다"로 재시도 없이 바로 알립니다. 그 밖의 오류만 1회 재시도합니다. 타임아웃은 30초입니다.
- 턴 중간에 실패하면 `sync_from_db()`로 Tool이 이미 바꾼 위치와 phase를 state에 다시 맞춥니다.

## 7. 데이터 저장 (SQLite)

| 테이블 | 내용 |
|---|---|
| `character` | 이름, 직업, HP, 능력치, 현재 방 (한 줄) |
| `inventory` | 아이템 ID, 개수 |
| `monster_state` | 방별 몬스터와 현재 HP |
| `room_state` | 방문 여부, 함정 발동 여부 |
| `room_items` | 방 바닥에 남은 아이템 |
| `game_state` | phase, 전투 턴 |

시나리오·몬스터·아이템·직업은 `data/*.json`에 두고, "새 게임"을 누르면 `create_character()`가 JSON을 읽어 DB를 처음 상태로 채웁니다.
