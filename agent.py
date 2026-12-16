"""LangGraph로 만든 AI 게임 마스터 Agent.

흐름 (한 턴)
  classify_intent ─(잘못된 입력)──────────────────────────────► narrate ─► END
        │
        ▼
     gm_agent ⇄ tool_node   (Tool 호출이 있으면 반복, 최대 5회)
        │
        ▼
    check_state ─(game_over / victory)─► game_end ─► END
        │
        └────────(그 외)─────────────────► narrate ─► END

콘솔 플레이: python agent.py
"""

import json
from typing import Annotated, TypedDict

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
from tools import ALL_TOOLS

INTENTS = ["이동", "조사", "전투", "아이템", "대화", "잘못된 입력"]
TERMINAL_PHASES = {"game_over", "victory"}
HISTORY_LIMIT = 20  # LLM에 보낼 최근 메시지 수 (너무 길어지지 않게)
TOOLS_BY_NAME = {t.name: t for t in ALL_TOOLS}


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
    elif boss_room and (boss is None or not boss["alive"]):
        phase = "victory"
        events.append("광산의 보스가 사라졌다. 플레이어의 승리!")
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
                if room_id == boss_room:
                    phase = "victory"
                    events.append("보스가 광산을 버리고 달아났다. 플레이어의 승리!")
    elif phase == "combat":
        phase, turn = "exploration", 0
        if monster and not monster["alive"]:
            events.append(f"{monster['name']}을(를) 쓰러뜨렸다. 전투 종료.")

    db.update_game_state(phase=phase, combat_turn=turn)
    return {"phase": phase, "combat_turn": turn, "current_room": room_id, "events": events}


# ── 노드 ──────────────────────────────────────────────


def make_nodes(llm):
    """LLM을 받아 그래프 노드 함수들을 만든다 (테스트에서 가짜 LLM을 넣을 수 있게)."""
    llm_with_tools = llm.bind_tools(ALL_TOOLS)

    def classify_intent(state: GameState) -> dict:
        """플레이어 입력을 6가지 의도 중 하나로 분류한다."""
        user_text = last_human_text(state)
        response = llm.invoke([
            SystemMessage(content=read_prompt(config.CLASSIFY_PROMPT_PATH)),
            HumanMessage(content=user_text),
        ])
        answer = config.get_text(response)
        # "잘못된 입력"을 먼저 검사해야 "입력" 같은 부분 일치에 속지 않음
        intent = next((i for i in reversed(INTENTS) if i in answer), "조사")
        log = {"type": "intent", "input": user_text, "intent": intent}
        return {"intent": intent, "tool_logs": state["tool_logs"] + [log]}

    def gm_agent(state: GameState) -> dict:
        """시스템 프롬프트 + 상황 + 대화 기록으로 LLM을 호출한다. Tool 호출 여부는 LLM이 정한다."""
        system = read_prompt(config.SYSTEM_PROMPT_PATH) + "\n\n" + status_text(state)
        messages = [SystemMessage(content=system)] + recent_messages(state["messages"])
        # Tool 반복 한도에 도달하면 Tool 없는 LLM으로 마무리하게 함
        model = llm_with_tools if state["tool_rounds"] < config.MAX_TOOL_CALLS_PER_TURN else llm
        return {"messages": [model.invoke(messages)]}

    def narrate(state: GameState) -> dict:
        """이번 턴 기록을 바탕으로 최종 GM 서술을 만든다."""
        return {"messages": narration_messages(state, llm)}

    def game_end(state: GameState) -> dict:
        """게임 오버 / 승리 마무리 서술을 만든다."""
        banner = "💀 게임 오버" if state["phase"] == "game_over" else "🏆 승리! 버려진 광산을 정복했습니다."
        return {"messages": narration_messages(state, llm, suffix=f"\n\n**{banner}**")}

    return classify_intent, gm_agent, narrate, game_end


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
    response = llm.invoke([
        SystemMessage(content=read_prompt(config.NARRATE_PROMPT_PATH)),
        HumanMessage(content=f"[이번 턴 기록]\n{record}"),
    ])
    updates.append(AIMessage(content=config.get_text(response) + suffix))
    return updates


def tool_node(state: GameState) -> dict:
    """마지막 AI 메시지의 Tool 호출을 실행하고, 결과 메시지와 로그를 남긴다."""
    last = state["messages"][-1]
    round_no = state["tool_rounds"] + 1
    tool_messages, logs = [], []

    for call in last.tool_calls:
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
    return evaluate_state()


# ── 분기 함수 (조건부 Edge) ───────────────────────────


def route_after_classify(state: GameState) -> str:
    """잘못된 입력이면 Tool 없이 바로 서술(거절)로 간다."""
    return "narrate" if state["intent"] == "잘못된 입력" else "gm_agent"


def route_after_gm(state: GameState) -> str:
    """Tool 호출이 있으면 tool_node로, 없으면 check_state로 간다."""
    last = state["messages"][-1]
    if isinstance(last, AIMessage) and last.tool_calls:
        return "tool_node"
    return "check_state"


def route_after_check(state: GameState) -> str:
    """게임이 끝났으면 game_end, 아니면 narrate."""
    return "game_end" if state["phase"] in TERMINAL_PHASES else "narrate"


# ── 그래프 조립 ───────────────────────────────────────


def build_graph(llm=None):
    """노드와 Edge를 연결해 실행 가능한 그래프를 만든다. llm을 안 주면 Gemini 사용."""
    if llm is None:
        llm = config.get_llm()
    classify_intent, gm_agent, narrate, game_end = make_nodes(llm)

    graph = StateGraph(GameState)
    graph.add_node("classify_intent", classify_intent)
    graph.add_node("gm_agent", gm_agent)
    graph.add_node("tool_node", tool_node)
    graph.add_node("check_state", check_state)
    graph.add_node("narrate", narrate)
    graph.add_node("game_end", game_end)

    graph.add_edge(START, "classify_intent")
    graph.add_conditional_edges("classify_intent", route_after_classify, ["gm_agent", "narrate"])
    graph.add_conditional_edges("gm_agent", route_after_gm, ["tool_node", "check_state"])
    graph.add_edge("tool_node", "gm_agent")  # 반복 (Tool 결과를 보고 다시 판단)
    graph.add_conditional_edges("check_state", route_after_check, ["game_end", "narrate"])
    graph.add_edge("narrate", END)
    graph.add_edge("game_end", END)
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
    }


def run_turn(graph, state: GameState, user_input: str) -> GameState:
    """플레이어 입력 한 번을 처리하고 새 상태를 반환한다."""
    if state["phase"] in TERMINAL_PHASES:
        msg = AIMessage(content="이미 끝난 모험입니다. '새 게임'으로 다시 시작하세요.")
        return {**state, "messages": state["messages"] + [HumanMessage(content=user_input), msg]}

    turn_input = {
        **state,
        "messages": state["messages"] + [HumanMessage(content=user_input)],
        "tool_logs": [],   # 로그는 턴마다 새로
        "tool_rounds": 0,
        "events": [],
    }
    return graph.invoke(turn_input)


# ── 콘솔 플레이 ───────────────────────────────────────


def print_logs(state: GameState) -> None:
    """이번 턴의 의도 분류와 Tool 호출 내역을 콘솔에 출력한다."""
    print("\n" + "─" * 20 + " 🎲 Agent 실행 로그 " + "─" * 20)
    for log in state["tool_logs"]:
        if log["type"] == "intent":
            print(f"[의도 분류] {log['intent']}")
        else:
            args = json.dumps(log["args"], ensure_ascii=False)
            result = json.dumps(log["result"], ensure_ascii=False)
            print(f"[Tool #{log['round']}] {log['tool']}({args})\n    → {result}")
    if not any(log["type"] == "tool" for log in state["tool_logs"]):
        print("(Tool 호출 없음)")
    for event in state["events"]:
        print(f"[이벤트] {event}")
    print(f"[상태] phase={state['phase']}, 위치={state['current_room']}, 전투 턴={state['combat_turn']}")
    print("─" * 60)


def main() -> None:
    """콘솔에서 게임을 플레이한다."""
    classes = db.load_classes()
    name = input("캐릭터 이름: ").strip() or "모험가"
    for cid, job in classes.items():
        print(f"  {cid}: {job['name']} - {job['description']}")
    class_id = input(f"직업 선택 ({'/'.join(classes)}): ").strip()
    if class_id not in classes:
        class_id = "warrior"
        print("알 수 없는 직업이라 전사로 시작합니다.")

    graph = build_graph()
    state = start_game(name, class_id)
    print("\n" + config.get_text(state["messages"][-1]))

    while state["phase"] not in TERMINAL_PHASES:
        user_input = input("\n> ").strip()
        if user_input in ("quit", "exit", "종료"):
            break
        if not user_input:
            continue
        try:
            state = run_turn(graph, state, user_input)
        except Exception as e:  # LLM 서버 과부하(503), 시간 초과 등
            print(f"\n⚠️ LLM 호출 실패: {str(e)[:200]}\n잠시 후 같은 행동을 다시 입력해 보세요.")
            continue
        print_logs(state)
        char = db.get_character()
        print(f"❤️ HP {char['hp']}/{char['max_hp']}")
        print("\nGM: " + config.get_text(state["messages"][-1]))


if __name__ == "__main__":
    main()
