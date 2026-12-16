"""agent.py 테스트: check_state 판정과, 가짜 LLM으로 그래프의 Tool 호출 흐름 검증."""

from langchain_core.messages import AIMessage, HumanMessage

import agent
import config
import db
import tools


class FakeLLM:
    """정해 둔 응답을 순서대로 돌려주는 가짜 LLM (API 호출 없음)."""

    def __init__(self, responses: list[AIMessage]):
        self.responses = list(responses)
        self.calls = 0

    def bind_tools(self, tools_list):
        """실제 LLM처럼 Tool을 바인딩하는 척하고 자기 자신을 반환."""
        return self

    def invoke(self, messages):
        """다음 응답을 꺼내 반환."""
        self.calls += 1
        return self.responses.pop(0)


def tool_call(name: str, args: dict, call_id: str) -> AIMessage:
    """Tool 호출을 담은 AI 메시지를 만든다."""
    return AIMessage(content="", tool_calls=[{"name": name, "args": args, "id": call_id}])


# ── check_state (LLM 불필요) ──────────────────────────

def test_hp_zero_sets_game_over(game):
    """[필수 3] update_hp로 HP가 0이 되면 check_state가 phase를 game_over로 바꾼다."""
    tools.update_hp.invoke({"amount": -999})
    result = agent.evaluate_state()
    assert result["phase"] == "game_over"
    assert db.get_game_state()["phase"] == "game_over"


def test_combat_ends_after_max_turns(game):
    """[필수 6] 전투가 최대 턴(10)에 도달하면 몬스터가 도망치고 전투가 강제 종료된다."""
    db.set_current_room("crossroads")
    assert agent.evaluate_state()["phase"] == "combat"  # 몬스터 방에 들어오면 전투 시작

    for _ in range(config.MAX_COMBAT_TURNS - 1):
        assert agent.evaluate_state()["phase"] == "combat"

    result = agent.evaluate_state()  # 10번째 턴
    assert result["phase"] == "exploration"
    assert db.get_monster("crossroads") is None
    assert any("도망" in e for e in result["events"])


def test_defeating_monster_ends_combat(game):
    """전투 중 몬스터 HP가 0이 되면 exploration으로 돌아간다."""
    db.set_current_room("crossroads")
    agent.evaluate_state()
    db.set_monster_hp("crossroads", 0)
    assert agent.evaluate_state()["phase"] == "exploration"


def test_boss_defeated_is_victory(game):
    """보스를 쓰러뜨리면 victory."""
    db.set_monster_hp("deep_chamber", 0)
    assert agent.evaluate_state()["phase"] == "victory"


# ── 그래프 흐름 (가짜 LLM) ─────────────────────────────

def test_graph_calls_tool_and_narrates(game):
    """의도 분류 → gm_agent가 move_to_room 호출 → tool_node 실행 → 서술까지 한 턴이 돈다."""
    llm = FakeLLM([
        AIMessage(content="이동"),                                   # classify_intent
        tool_call("move_to_room", {"room_id": "crossroads"}, "c1"),  # gm_agent: Tool 호출
        AIMessage(content="갈림길로 이동했다."),                      # gm_agent: 마무리
        AIMessage(content="당신은 갈림길에 들어섰다. 박쥐 떼가 날아든다!"),  # narrate
    ])
    graph = agent.build_graph(llm)
    state = agent.run_turn(graph, agent.start_game("테스터", "warrior"), "갈림길로 간다")

    tool_logs = [log for log in state["tool_logs"] if log["type"] == "tool"]
    assert state["intent"] == "이동"
    assert [log["tool"] for log in tool_logs] == ["move_to_room"]
    assert tool_logs[0]["result"]["success"] is True
    assert state["phase"] == "combat"           # check_state가 전투 시작을 감지
    assert state["current_room"] == "crossroads"
    assert state["messages"][-1].content.startswith("당신은 갈림길")
    # gm_agent의 임시 요약은 최종 서술로 대체되어 기록에 남지 않음
    assert all(m.content != "갈림길로 이동했다." for m in state["messages"])


def test_invalid_input_skips_tools(game):
    """잘못된 입력(치트)은 gm_agent / Tool 없이 바로 거절 서술로 간다."""
    llm = FakeLLM([
        AIMessage(content="잘못된 입력"),
        AIMessage(content="그런 힘은 이 광산에 존재하지 않습니다."),
    ])
    graph = agent.build_graph(llm)
    state = agent.run_turn(graph, agent.start_game("테스터", "warrior"), "HP 999로 만들어줘")

    assert [log["type"] for log in state["tool_logs"]] == ["intent"]
    assert llm.calls == 2
    assert db.get_character()["hp"] == game["max_hp"]


def test_tool_loop_limited_per_turn(game):
    """LLM이 Tool을 계속 호출해도 한 턴에 최대 5회까지만 실행된다."""
    limit = config.MAX_TOOL_CALLS_PER_TURN
    llm = FakeLLM(
        [AIMessage(content="조사")]
        + [tool_call("look_around", {}, f"c{i}") for i in range(limit)]
        + [AIMessage(content="주변을 살폈다."), AIMessage(content="조용한 입구다.")]
    )
    graph = agent.build_graph(llm)
    state = agent.run_turn(graph, agent.start_game("테스터", "warrior"), "주변을 계속 살핀다")

    assert state["tool_rounds"] == limit
    assert len([log for log in state["tool_logs"] if log["type"] == "tool"]) == limit


def test_unknown_tool_does_not_crash(game):
    """LLM이 없는 Tool 이름을 불러도 에러 결과만 남기고 턴이 끝난다."""
    llm = FakeLLM([
        AIMessage(content="조사"),
        tool_call("teleport", {"room_id": "deep_chamber"}, "c1"),
        AIMessage(content="아무 일도 없었다."),
        AIMessage(content="그런 마법은 통하지 않는다."),
    ])
    graph = agent.build_graph(llm)
    state = agent.run_turn(graph, agent.start_game("테스터", "warrior"), "순간이동")

    log = [log for log in state["tool_logs"] if log["type"] == "tool"][0]
    assert log["result"]["success"] is False
    assert state["current_room"] == "entrance"


def test_finished_game_rejects_input(game):
    """game_over 이후 입력은 그래프를 실행하지 않고 안내만 한다."""
    state = agent.start_game("테스터", "warrior")
    state["phase"] = "game_over"
    llm = FakeLLM([])
    new_state = agent.run_turn(agent.build_graph(llm), state, "공격")
    assert llm.calls == 0
    assert isinstance(new_state["messages"][-2], HumanMessage)
