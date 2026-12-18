"""LangGraph로 만든 AI 게임 마스터 Agent.

흐름 (한 턴)
  classify_intent ─(잘못된 입력)──────────────────────────────► narrate ──┐
        │                                                                     │
        ▼                                                                     ▼
     gm_agent ⇄ tool_node   (Tool 호출이 있으면 반복, 최대 5회)        verify_narration
        │                                                         (숫자 틀리면 다시 서술 1회,
        ▼                                                          또 틀리면 요약으로 대체) ─► END
    check_state ─(game_over / victory)─► game_end ──────────────────────────┘
        │
        └────────(그 외)─────────────────► narrate

콘솔 플레이: python agent.py
"""

import json
from typing import Annotated, Callable, TypedDict

from langchain_core.messages import (
    AIMessage,
    BaseMessage,
    HumanMessage,
    RemoveMessage,
    SystemMessage,
    ToolMessage,
)
from langgraph.graph import END, START, StateGraph
from langgraph.graph.message import add_messages

import config
import db
import verify
from tools import ALL_TOOLS

INTENTS = ["이동", "조사", "전투", "아이템", "대화", "잘못된 입력"]
INVALID = "잘못된 입력"
TERMINAL_PHASES = {"game_over", "victory"}
HISTORY_LIMIT = 20  # LLM에 보낼 최근 메시지 수 (너무 길어지지 않게)
TOOLS_BY_NAME = {t.name: t for t in ALL_TOOLS}

QUOTA_MESSAGE = "사용량 한도 초과, 잠시 후 다시 시도하세요."
BUSY_MESSAGE = "Gemini 서버가 바쁩니다. 잠시 후 다시 입력하세요."


class GameState(TypedDict):
    """그래프가 노드 사이에서 주고받는 상태."""
    messages: Annotated[list[BaseMessage], add_messages]  # 대화 기록 (누적)
    phase: str            # "exploration" | "combat" | "game_over" | "victory"
    current_room: str
    combat_turn: int
    tool_logs: list[dict]  # 이번 턴의 실행 로그 (의도 분류 + Tool 호출)
    intent: str            # 이번 턴의 의도 분류 결과
    tool_rounds: int       # 이번 턴에 gm_agent → tool_node를 몇 번 돌았는지
    events: list[str]      # check_state가 발견한 게임 이벤트 (서술에 반영)
    llm_calls: int         # 이번 턴에 LLM을 호출한 횟수
    narration_retries: int        # 이번 턴에 서술을 다시 쓴 횟수
    narration_feedback: list[str]  # 서술 검증에서 찾은 숫자 오류 (다시 쓸 때 LLM에게 전달)


# ── LLM 호출 (오류 종류별 처리) ───────────────────────


class LLMError(Exception):
    """사용자에게 그대로 보여줄 수 있는 LLM 호출 실패."""


def call_llm(model, messages: list) -> AIMessage:
    """LLM을 호출한다. 429는 재시도 없이 '사용량 초과', 503/504·시간 초과는 '서버 바쁨'으로 바로 알린다.

    그 밖의 오류(네트워크 끊김 등)만 config.LLM_MAX_RETRIES번까지 다시 시도한다.
    """
    attempt = 0
    while True:
        try:
            return model.invoke(messages)
        except Exception as e:
            text = f"{type(e).__name__} {e}".upper()
            if "429" in text or "RESOURCE_EXHAUSTED" in text:
                raise LLMError(QUOTA_MESSAGE) from e
            if any(k in text for k in ["503", "504", "UNAVAILABLE", "DEADLINE", "TIMEOUT", "TIMED OUT"]):
                raise LLMError(BUSY_MESSAGE) from e
            attempt += 1
            if attempt > config.LLM_MAX_RETRIES:
                raise LLMError(f"LLM 호출 실패: {str(e)[:200]}") from e


# ── 도우미 함수 ───────────────────────────────────────


def read_prompt(path) -> str:
    """프롬프트 파일을 읽는다."""
    return path.read_text(encoding="utf-8")


def status_text(state: GameState) -> str:
    """현재 게임 상황을 LLM에게 알려줄 짧은 텍스트로 만든다."""
    rooms = db.load_scenario()["rooms"]
    room = rooms.get(state["current_room"], {})
    return (
        f"[현재 상황] 위치: {room.get('name', state['current_room'])} ({state['current_room']}), "
        f"단계: {state['phase']}, 전투 턴: {state['combat_turn']}/{config.MAX_COMBAT_TURNS}, "
        f"플레이어 의도: {state.get('intent', '')}"
    )


def recent_messages(messages: list[BaseMessage]) -> list[BaseMessage]:
    """최근 메시지만 잘라 반환한다. Tool 결과가 맨 앞에 오지 않도록 사람 메시지부터 시작한다."""
    recent = messages[-HISTORY_LIMIT:]
    while recent and not isinstance(recent[0], HumanMessage):
        recent = recent[1:]
    return recent


def last_human_text(state: GameState) -> str:
    """이번 턴 플레이어 입력을 찾는다."""
    for msg in reversed(state["messages"]):
        if isinstance(msg, HumanMessage):
            return str(msg.content)
    return ""


def boss_room_id() -> str | None:
    """보스 몬스터가 배치된 방 ID를 찾는다."""
    monsters = db.load_monsters()
    for room_id, room in db.load_scenario()["rooms"].items():
        if room["monster"] and monsters[room["monster"]]["is_boss"]:
            return room_id
    return None


def classify_by_rule(text: str) -> str | None:
    """키워드 규칙으로 의도를 분류한다. 치트 키워드는 바로 '잘못된 입력', 의도가 0개나 2개 이상이면 None(애매함)."""
    rules = db.load_json(config.INTENT_KEYWORDS_PATH)
    lowered = text.lower()
    if any(k in lowered for k in rules[INVALID]):
        return INVALID
    matched = [intent for intent, words in rules.items()
               if intent != INVALID and any(k in lowered for k in words)]
    return matched[0] if len(matched) == 1 else None


# ── 상태 판정 (LLM 없이 순수 Python, 테스트하기 쉬움) ──


def evaluate_state() -> dict:
    """DB를 보고 phase / 전투 턴을 갱신하고, 바뀐 값과 이벤트 목록을 반환한다."""
    char = db.get_character()
    game = db.get_game_state()
    phase, turn = game["phase"], game["combat_turn"]
    room_id = char["current_room"]
    events: list[str] = []

    boss_room = boss_room_id()
    boss = db.get_monster(boss_room) if boss_room else None
    monster = db.get_monster(room_id)
    monster_alive = bool(monster and monster["alive"])

    if char["hp"] <= 0:
        phase = "game_over"
        events.append("플레이어의 HP가 0이 되어 쓰러졌다. 게임 오버.")
    elif boss and not boss["alive"]:
        phase = "victory"
        events.append(f"{boss['name']}을(를) 쓰러뜨렸다. 플레이어의 승리!")
    elif monster_alive:
        if phase != "combat":
            phase, turn = "combat", 0
            events.append(f"{monster['name']}와(과) 전투가 시작되었다.")
        else:
            turn += 1
            if turn >= config.MAX_COMBAT_TURNS:
                # 턴 제한: 몬스터가 도망치며 전투 강제 종료
                db.remove_monster(room_id)
                phase, turn = "exploration", 0
                events.append(f"전투가 {config.MAX_COMBAT_TURNS}턴을 넘겨 {monster['name']}이(가) 어둠 속으로 도망쳤다.")
                if monster["is_boss"]:
                    phase = "game_over"
                    events.append("보스가 도망쳤다. 미션 실패.")
    elif phase == "combat":
        phase, turn = "exploration", 0
        if monster and not monster["alive"]:
            events.append(f"{monster['name']}을(를) 쓰러뜨렸다. 전투 종료.")

    db.update_game_state(phase=phase, combat_turn=turn)
    return {"phase": phase, "combat_turn": turn, "current_room": room_id, "events": events}


# ── 노드 ──────────────────────────────────────────────


def make_nodes(llm, progress: Callable[[str], None]):
    """LLM과 진행 표시 함수를 받아 그래프 노드 함수들을 만든다 (테스트에서 가짜 LLM을 넣을 수 있게)."""
    llm_with_tools = llm.bind_tools(ALL_TOOLS)

    def classify_intent(state: GameState) -> dict:
        """플레이어 입력을 키워드 규칙으로 먼저 분류하고, 애매할 때만 LLM을 쓴다."""
        progress("🔎 의도 분류 중...")
        user_text = last_human_text(state)
        intent = classify_by_rule(user_text)
        method, calls = "키워드", state["llm_calls"]

        if intent is None:
            progress("🔎 키워드로 판단이 애매해 LLM에게 분류를 요청합니다...")
            response = call_llm(llm, [
                SystemMessage(content=read_prompt(config.CLASSIFY_PROMPT_PATH)),
                HumanMessage(content=user_text),
            ])
            answer = config.get_text(response)
            # "잘못된 입력"을 먼저 검사해야 "입력" 같은 부분 일치에 속지 않음
            intent = next((i for i in reversed(INTENTS) if i in answer), "조사")
            method, calls = "LLM", calls + 1

        progress(f"   → {intent} ({method})")
        log = {"type": "intent", "input": user_text, "intent": intent, "method": method}
        return {"intent": intent, "tool_logs": state["tool_logs"] + [log], "llm_calls": calls}

    def gm_agent(state: GameState) -> dict:
        """시스템 프롬프트 + 상황 + 대화 기록으로 LLM을 호출한다. Tool 호출 여부는 LLM이 정한다."""
        progress("🧙 GM 판단 중...")
        system = read_prompt(config.SYSTEM_PROMPT_PATH) + "\n\n" + status_text(state)
        messages = [SystemMessage(content=system)] + recent_messages(state["messages"])
        # Tool 반복 한도에 도달하면 Tool 없는 LLM으로 마무리하게 함
        model = llm_with_tools if state["tool_rounds"] < config.MAX_TOOL_CALLS_PER_TURN else llm
        response = call_llm(model, messages)
        return {"messages": [response], "llm_calls": state["llm_calls"] + 1}

    def tool_node(state: GameState) -> dict:
        """마지막 AI 메시지의 Tool 호출을 실행하고, 결과 메시지와 로그를 남긴다."""
        last = state["messages"][-1]
        round_no = state["tool_rounds"] + 1
        tool_messages, logs = [], []

        for call in last.tool_calls:
            progress(f"🛠️ Tool 실행: {call['name']}({json.dumps(call['args'], ensure_ascii=False)})")
            tool = TOOLS_BY_NAME.get(call["name"])
            if tool is None:
                result = {"success": False, "error": f"없는 Tool입니다: {call['name']}"}
            else:
                result = tool.invoke(call["args"])
            tool_messages.append(ToolMessage(
                content=json.dumps(result, ensure_ascii=False),
                tool_call_id=call["id"],
                name=call["name"],
            ))
            logs.append({"type": "tool", "round": round_no, "tool": call["name"],
                         "args": call["args"], "result": result})

        return {"messages": tool_messages, "tool_logs": state["tool_logs"] + logs, "tool_rounds": round_no}

    def check_state(state: GameState) -> dict:
        """HP, 몬스터 생존, 전투 턴 수를 보고 phase를 갱신한다."""
        progress("📊 게임 상태 확인 중...")
        return evaluate_state()

    def narrate(state: GameState) -> dict:
        """이번 턴 기록을 바탕으로 최종 GM 서술을 만든다."""
        progress("📜 서술 다시 쓰는 중 (숫자 오류 수정)..." if state["narration_retries"] else "📜 서술 중...")
        return {"messages": narration_messages(state, llm), "llm_calls": state["llm_calls"] + 1}

    def game_end(state: GameState) -> dict:
        """게임 오버 / 미션 실패 / 승리 마무리 서술을 만든다."""
        progress("📜 엔딩 다시 쓰는 중 (숫자 오류 수정)..." if state["narration_retries"] else "📜 엔딩 서술 중...")
        return {"messages": narration_messages(state, llm, suffix=ending_banner(state["phase"])),
                "llm_calls": state["llm_calls"] + 1}

    def verify_narration(state: GameState) -> dict:
        """서술 속 숫자를 Tool 결과와 비교한다. 틀리면 1번 다시 쓰게 하고, 또 틀리면 요약으로 대체한다."""
        progress("🔍 서술 검증 중...")
        last = state["messages"][-1]
        problems = check_narration(state, config.get_text(last))
        attempt = state["narration_retries"] + 1
        log = {"type": "verify", "attempt": attempt, "problems": problems}

        if not problems:
            log["action"] = "pass"
            return {"tool_logs": state["tool_logs"] + [log], "narration_feedback": []}

        if state["narration_retries"] < config.MAX_NARRATION_RETRIES:
            # 틀린 서술은 지우고, 오류 목록을 들고 narrate(또는 game_end)로 돌아감
            log["action"] = "retry"
            progress(f"   → 숫자 오류 {len(problems)}개 발견, 서술을 다시 씁니다.")
            return {"messages": [RemoveMessage(id=last.id)],
                    "tool_logs": state["tool_logs"] + [log],
                    "narration_retries": attempt,
                    "narration_feedback": problems}

        # 다시 써도 틀림 → Tool 결과로 만든 요약 문장으로 대체
        log["action"] = "fallback"
        progress("   → 다시 써도 숫자가 틀려 Tool 결과 요약으로 대체합니다.")
        text = verify.fallback_text(state["tool_logs"], state["events"], state["intent"] == INVALID)
        if state["phase"] in TERMINAL_PHASES:
            text += ending_banner(state["phase"])
        return {"messages": [RemoveMessage(id=last.id), AIMessage(content=text)],
                "tool_logs": state["tool_logs"] + [log]}

    return classify_intent, gm_agent, tool_node, check_state, narrate, game_end, verify_narration


def ending_banner(phase: str) -> str:
    """엔딩 서술 끝에 붙일 배너 (승리 / 미션 실패 / 게임 오버)."""
    if phase == "victory":
        banner = "🏆 승리! 버려진 광산을 정복했습니다."
    elif db.get_character()["hp"] > 0:
        banner = "🏃 미션 실패: 보스가 도망쳤습니다."
    else:
        banner = "💀 게임 오버"
    return f"\n\n**{banner}**"


def check_narration(state: GameState, text: str) -> list[str]:
    """이번 턴 기록과 현재 상태를 모아 verify.find_problems()로 서술의 숫자 오류를 찾는다."""
    char = db.get_character()
    context_numbers = {char["hp"], char["max_hp"], state["combat_turn"], config.MAX_COMBAT_TURNS}
    context_texts = [last_human_text(state)] + state["events"]
    return verify.find_problems(text, state["tool_logs"], context_numbers, context_texts)


def narration_messages(state: GameState, llm, suffix: str = "") -> list:
    """narrate 프롬프트로 서술을 생성하고, gm_agent의 임시 요약 메시지는 기록에서 지운다."""
    logs_text = "\n".join(
        f"- {log['tool']}({json.dumps(log['args'], ensure_ascii=False)}) → "
        f"{json.dumps(log['result'], ensure_ascii=False)}"
        for log in state["tool_logs"] if log["type"] == "tool"
    ) or "- (호출한 Tool 없음)"

    updates: list = []
    last = state["messages"][-1]
    draft = ""
    if isinstance(last, AIMessage) and not last.tool_calls:
        draft = config.get_text(last)
        updates.append(RemoveMessage(id=last.id))  # 최종 서술로 대체

    record = (
        f"{status_text(state)}\n"
        f"플레이어 입력: {last_human_text(state)}\n"
        f"Tool 호출 기록:\n{logs_text}\n"
        f"GM 요약: {draft or '(없음)'}\n"
        f"게임 이벤트: {' / '.join(state['events']) or '(없음)'}"
    )
    if state["narration_feedback"]:
        record += ("\n\n[이전 서술의 숫자 오류: 반드시 고칠 것. 숫자는 Tool 호출 기록의 값만 사용]\n"
                   + "\n".join(f"- {p}" for p in state["narration_feedback"]))
    response = call_llm(llm, [
        SystemMessage(content=read_prompt(config.NARRATE_PROMPT_PATH)),
        HumanMessage(content=f"[이번 턴 기록]\n{record}"),
    ])
    updates.append(AIMessage(content=config.get_text(response) + suffix))
    return updates


# ── 분기 함수 (조건부 Edge) ───────────────────────────


def route_after_classify(state: GameState) -> str:
    """잘못된 입력이면 Tool 없이 바로 서술(거절)로 간다."""
    return "narrate" if state["intent"] == INVALID else "gm_agent"


def route_after_gm(state: GameState) -> str:
    """Tool 호출이 있으면 tool_node로, 없으면 check_state로 간다."""
    last = state["messages"][-1]
    if isinstance(last, AIMessage) and last.tool_calls:
        return "tool_node"
    return "check_state"


def route_after_check(state: GameState) -> str:
    """게임이 끝났으면 game_end, 아니면 narrate."""
    return "game_end" if state["phase"] in TERMINAL_PHASES else "narrate"


def route_after_verify(state: GameState) -> str:
    """검증이 다시 쓰기를 요청했으면 서술을 만든 노드로 돌아가고, 아니면 끝낸다."""
    last_log = state["tool_logs"][-1]
    if last_log["type"] == "verify" and last_log["action"] == "retry":
        return "game_end" if state["phase"] in TERMINAL_PHASES else "narrate"
    return END


# ── 그래프 조립 ───────────────────────────────────────


def build_graph(llm=None, progress: Callable[[str], None] | None = None):
    """노드와 Edge를 연결해 실행 가능한 그래프를 만든다.

    llm을 안 주면 Gemini를 쓰고, progress를 주면 각 단계 시작 때 진행 메시지를 넘긴다.
    """
    if llm is None:
        llm = config.get_llm()
    if progress is None:
        progress = lambda message: None  # 진행 표시가 필요 없으면 아무것도 안 함
    classify_intent, gm_agent, tool_node, check_state, narrate, game_end, verify_narration = make_nodes(llm, progress)

    graph = StateGraph(GameState)
    graph.add_node("classify_intent", classify_intent)
    graph.add_node("gm_agent", gm_agent)
    graph.add_node("tool_node", tool_node)
    graph.add_node("check_state", check_state)
    graph.add_node("narrate", narrate)
    graph.add_node("game_end", game_end)
    graph.add_node("verify_narration", verify_narration)

    graph.add_edge(START, "classify_intent")
    graph.add_conditional_edges("classify_intent", route_after_classify, ["gm_agent", "narrate"])
    graph.add_conditional_edges("gm_agent", route_after_gm, ["tool_node", "check_state"])
    graph.add_edge("tool_node", "gm_agent")  # 반복 (Tool 결과를 보고 다시 판단)
    graph.add_conditional_edges("check_state", route_after_check, ["game_end", "narrate"])
    graph.add_edge("narrate", "verify_narration")
    graph.add_edge("game_end", "verify_narration")
    # 반복: 숫자가 틀리면 서술을 다시 쓰러 돌아감 (최대 1번)
    graph.add_conditional_edges("verify_narration", route_after_verify, ["narrate", "game_end", END])
    return graph.compile()


# ── 게임 진행 함수 (콘솔 / Streamlit 공용) ────────────


def start_game(name: str, class_id: str) -> GameState:
    """새 캐릭터를 만들고 첫 상태(인트로 메시지 포함)를 반환한다."""
    char = db.create_character(name, class_id)
    scenario = db.load_scenario()
    room = scenario["rooms"][char["current_room"]]
    intro = (f"**{scenario['title']}**\n\n{scenario['intro']}\n\n"
             f"📍 {room['name']}: {room['description']}")
    return {
        "messages": [AIMessage(content=intro)],
        "phase": "exploration",
        "current_room": char["current_room"],
        "combat_turn": 0,
        "tool_logs": [],
        "intent": "",
        "tool_rounds": 0,
        "events": [],
        "llm_calls": 0,
        "narration_retries": 0,
        "narration_feedback": [],
    }


def sync_from_db(state: GameState) -> GameState:
    """턴 도중 실패했을 때, Tool이 이미 바꾼 DB 값(위치, phase, 전투 턴)에 state를 맞춘다."""
    game = db.get_game_state()
    return {**state, "current_room": db.get_character()["current_room"],
            "phase": game["phase"], "combat_turn": game["combat_turn"]}


def run_turn(graph, state: GameState, user_input: str) -> GameState:
    """플레이어 입력 한 번을 처리하고 새 상태를 반환한다. LLM 실패 시 LLMError가 난다."""
    if state["phase"] in TERMINAL_PHASES:
        msg = AIMessage(content="이미 끝난 모험입니다. '새 게임'으로 다시 시작하세요.")
        return {**state, "messages": state["messages"] + [HumanMessage(content=user_input), msg]}

    turn_input = {
        **state,
        "messages": state["messages"] + [HumanMessage(content=user_input)],
        "tool_logs": [],   # 로그와 카운터는 턴마다 새로
        "tool_rounds": 0,
        "events": [],
        "llm_calls": 0,
        "narration_retries": 0,
        "narration_feedback": [],
    }
    return graph.invoke(turn_input)


# ── 콘솔 플레이 ───────────────────────────────────────


def parse_class_choice(choice: str, classes: dict) -> str | None:
    """번호(1~3), 직업 ID(warrior), 한국어 이름(전사) 중 무엇으로 입력해도 직업 ID를 찾는다."""
    choice = choice.strip().lower()
    ids = list(classes)
    if choice.isdigit() and 1 <= int(choice) <= len(ids):
        return ids[int(choice) - 1]
    for cid, job in classes.items():
        if choice in (cid, job["name"]):
            return cid
    return None


def ask_character() -> tuple[str, str]:
    """콘솔에서 캐릭터 이름과 직업을 입력받는다."""
    classes = db.load_classes()
    name = input("캐릭터 이름: ").strip() or "모험가"

    print("\n직업을 고르세요.")
    for i, job in enumerate(classes.values(), start=1):
        stats = ", ".join(f"{k} {v:+d}" for k, v in job["stats"].items())
        print(f"  {i}. {job['name']} (HP {job['max_hp']}, {stats}) - {job['description']}")

    while True:
        class_id = parse_class_choice(input("번호 또는 이름 입력 (예: 1, 전사): "), classes)
        if class_id:
            return name, class_id
        print("1~3 또는 전사/도적/마법사 중에서 골라 주세요.")


def verify_label(log: dict) -> str:
    """서술 검증 로그를 사람이 읽을 문구로 바꾼다 (콘솔 / Streamlit 공용)."""
    if log["action"] == "retry":
        return "🔁 서술 수정 1회 (숫자 오류 발견 → 다시 씀)"
    if log["action"] == "fallback":
        return "⚠️ 다시 써도 숫자가 틀려 Tool 결과 요약으로 대체"
    return "✅ 서술 검증 통과" if log["attempt"] == 1 else "✅ 수정된 서술 검증 통과"


def print_progress(message: str) -> None:
    """진행 상황을 바로 콘솔에 출력한다."""
    print(message, flush=True)


def print_logs(state: GameState) -> None:
    """이번 턴의 의도 분류와 Tool 호출 내역을 콘솔에 출력한다."""
    print("\n" + "─" * 20 + " 🎲 Agent 실행 로그 " + "─" * 20)
    for log in state["tool_logs"]:
        if log["type"] == "intent":
            print(f"[의도 분류] {log['intent']} ({log['method']})")
        elif log["type"] == "verify":
            print(f"[서술 검증] {verify_label(log)}")
            for problem in log["problems"]:
                print(f"    - {problem}")
        else:
            args = json.dumps(log["args"], ensure_ascii=False)
            result = json.dumps(log["result"], ensure_ascii=False)
            print(f"[Tool #{log['round']}] {log['tool']}({args})\n    → {result}")
    if not any(log["type"] == "tool" for log in state["tool_logs"]):
        print("(Tool 호출 없음)")
    for event in state["events"]:
        print(f"[이벤트] {event}")
    print(f"[LLM 호출] {state['llm_calls']}회")
    print(f"[상태] phase={state['phase']}, 위치={state['current_room']}, 전투 턴={state['combat_turn']}")
    print("─" * 60)


def main() -> None:
    """콘솔에서 게임을 플레이한다."""
    name, class_id = ask_character()
    graph = build_graph(progress=print_progress)
    state = start_game(name, class_id)
    print(f"\n{name} ({db.load_classes()[class_id]['name']})의 모험이 시작됩니다.")
    print("\n" + config.get_text(state["messages"][-1]))

    while state["phase"] not in TERMINAL_PHASES:
        user_input = input("\n> ").strip()
        if user_input in ("quit", "exit", "종료"):
            break
        if not user_input:
            continue
        try:
            state = run_turn(graph, state, user_input)
        except LLMError as e:
            print(f"\n⚠️ {e}")
            state = sync_from_db(state)
            continue
        print_logs(state)
        char = db.get_character()
        print(f"❤️ HP {char['hp']}/{char['max_hp']}")
        print("\nGM: " + config.get_text(state["messages"][-1]))


if __name__ == "__main__":
    main()
