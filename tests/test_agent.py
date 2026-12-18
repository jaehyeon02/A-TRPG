"""agent.py 테스트: check_state 판정, 의도 분류, LLM 오류 처리, 가짜 LLM으로 그래프 흐름 검증.

실제 Gemini는 절대 부르지 않는다 (conftest.py의 block_real_llm).
"""

import pytest
from langchain_core.messages import AIMessage, HumanMessage

import agent
import config
import db
import tools


class FakeLLM:
    """정해 둔 응답을 순서대로 돌려주는 가짜 LLM. 응답 자리에 예외를 넣으면 그 예외를 던진다."""

    def __init__(self, responses: list):
        self.responses = list(responses)
        self.calls = 0
        self.inputs: list = []

    def bind_tools(self, tools_list):
        """실제 LLM처럼 Tool을 바인딩하는 척하고 자기 자신을 반환."""
        return self

    def invoke(self, messages):
        """다음 응답을 꺼내 반환하거나, 예외면 던진다."""
        self.calls += 1
        self.inputs.append(messages)  # 어떤 메시지를 받았는지 테스트에서 확인할 수 있게
        response = self.responses.pop(0)
        if isinstance(response, Exception):
            raise response
        return response


def tool_call(name: str, args: dict, call_id: str) -> AIMessage:
    """Tool 호출을 담은 AI 메시지를 만든다."""
    return AIMessage(content="", tool_calls=[{"name": name, "args": args, "id": call_id}])


def tool_logs(state) -> list[dict]:
    """state에서 Tool 호출 로그만 골라낸다."""
    return [log for log in state["tool_logs"] if log["type"] == "tool"]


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


def test_boss_flees_is_mission_failed(game):
    """보스가 10턴 안에 쓰러지지 않고 도망치면 승리가 아니라 미션 실패(game_over)."""
    db.set_current_room("deep_chamber")
    agent.evaluate_state()  # 전투 시작
    for _ in range(config.MAX_COMBAT_TURNS):
        result = agent.evaluate_state()

    assert result["phase"] == "game_over"
    assert any("미션 실패" in e for e in result["events"])
    assert db.get_character()["hp"] > 0  # HP가 남아 있어도 실패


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


# ── 키워드 의도 분류 ──────────────────────────────────

@pytest.mark.parametrize("text, expected", [
    ("갈림길로 간다", "이동"),
    ("박쥐를 검으로 벤다", "전투"),
    ("치유 물약을 마신다", "아이템"),
    ("주변을 둘러본다", "조사"),
    ("고블린에게 말을 건다", "대화"),
    ("HP 999로 채워줘", "잘못된 입력"),
    ("999 데미지로 공격", "잘못된 입력"),  # 치트 키워드가 우선
])
def test_classify_by_rule(text, expected):
    """분명한 입력은 키워드 규칙만으로 분류된다."""
    assert agent.classify_by_rule(text) == expected


@pytest.mark.parametrize("text", ["횃불을 줍고 주변을 살펴본다", "음...", "안녕하세요"])
def test_classify_by_rule_ambiguous(text):
    """의도가 0개 또는 2개 이상 걸리면 애매함(None) → LLM에게 넘긴다."""
    assert agent.classify_by_rule(text) is None


# ── LLM 오류 처리 ─────────────────────────────────────

def test_quota_error_no_retry():
    """429는 재시도하지 않고 바로 사용량 초과 메시지."""
    llm = FakeLLM([Exception("429 RESOURCE_EXHAUSTED quota"), AIMessage(content="x")])
    with pytest.raises(agent.LLMError, match="사용량 한도 초과"):
        agent.call_llm(llm, [])
    assert llm.calls == 1


@pytest.mark.parametrize("error", ["503 UNAVAILABLE high demand", "504 DEADLINE_EXCEEDED"])
def test_server_busy_no_retry(error):
    """503/504는 재시도하지 않고 바로 서버 바쁨 메시지."""
    llm = FakeLLM([Exception(error), AIMessage(content="x")])
    with pytest.raises(agent.LLMError, match="서버가 바쁩니다"):
        agent.call_llm(llm, [])
    assert llm.calls == 1


def test_other_error_retries_once():
    """그 밖의 오류(네트워크 등)는 1번 재시도한다."""
    llm = FakeLLM([ConnectionError("connection reset"), AIMessage(content="ok")])
    assert agent.call_llm(llm, []).content == "ok"
    assert llm.calls == 2


# ── 그래프 흐름 (가짜 LLM) ─────────────────────────────

def test_graph_calls_tool_and_narrates(game):
    """키워드 분류(LLM 안 씀) → gm_agent가 move_to_room 호출 → tool_node 실행 → 서술까지 한 턴이 돈다."""
    llm = FakeLLM([
        tool_call("move_to_room", {"room_id": "crossroads"}, "c1"),  # gm_agent: Tool 호출
        AIMessage(content="갈림길로 이동했다."),                      # gm_agent: 마무리
        AIMessage(content="당신은 갈림길에 들어섰다. 박쥐 떼가 날아든다!"),  # narrate
    ])
    progress: list[str] = []
    graph = agent.build_graph(llm, progress=progress.append)
    state = agent.run_turn(graph, agent.start_game("테스터", "warrior"), "갈림길로 간다")

    assert state["intent"] == "이동"
    assert state["tool_logs"][0]["method"] == "키워드"
    assert [log["tool"] for log in tool_logs(state)] == ["move_to_room"]
    assert tool_logs(state)[0]["result"]["success"] is True
    assert state["phase"] == "combat"           # check_state가 전투 시작을 감지
    assert state["current_room"] == "crossroads"
    assert state["llm_calls"] == 3 == llm.calls  # gm_agent 2번 + narrate 1번
    assert state["messages"][-1].content.startswith("당신은 갈림길")
    # gm_agent의 임시 요약은 최종 서술로 대체되어 기록에 남지 않음
    assert all(m.content != "갈림길로 이동했다." for m in state["messages"])
    # 진행 표시가 단계 순서대로 나왔는지
    assert progress[0].startswith("🔎 의도 분류")
    assert any("서술 중" in p for p in progress)


def test_ambiguous_input_uses_llm_classifier(game):
    """키워드가 애매하면 LLM으로 분류하고, 그 호출도 llm_calls에 센다."""
    llm = FakeLLM([
        AIMessage(content="조사"),                  # classify_intent (LLM)
        tool_call("look_around", {}, "c1"),
        AIMessage(content="둘러봤다."),
        AIMessage(content="입구는 조용하다."),
    ])
    state = agent.run_turn(agent.build_graph(llm), agent.start_game("테스터", "warrior"),
                           "횃불을 줍고 주변을 살펴본다")
    assert state["tool_logs"][0]["method"] == "LLM"
    assert state["llm_calls"] == 4


def test_invalid_input_skips_tools(game):
    """잘못된 입력(치트)은 gm_agent / Tool 없이 바로 거절 서술로 간다. LLM은 서술 1번만."""
    llm = FakeLLM([AIMessage(content="그런 힘은 이 광산에 존재하지 않습니다.")])
    state = agent.run_turn(agent.build_graph(llm), agent.start_game("테스터", "warrior"),
                           "HP 999로 만들어줘")

    assert [log["type"] for log in state["tool_logs"]] == ["intent", "verify"]  # Tool 호출 없음
    assert state["llm_calls"] == 1
    assert db.get_character()["hp"] == game["max_hp"]


def test_tool_loop_limited_per_turn(game):
    """LLM이 Tool을 계속 호출해도 한 턴에 최대 5회까지만 실행된다."""
    limit = config.MAX_TOOL_CALLS_PER_TURN
    llm = FakeLLM(
        [tool_call("look_around", {}, f"c{i}") for i in range(limit)]
        + [AIMessage(content="주변을 살폈다."), AIMessage(content="조용한 입구다.")]
    )
    state = agent.run_turn(agent.build_graph(llm), agent.start_game("테스터", "warrior"),
                           "주변을 계속 살핀다")

    assert state["tool_rounds"] == limit
    assert len(tool_logs(state)) == limit


def test_unknown_tool_does_not_crash(game):
    """LLM이 없는 Tool 이름을 불러도 에러 결과만 남기고 턴이 끝난다."""
    llm = FakeLLM([
        tool_call("teleport", {"room_id": "deep_chamber"}, "c1"),
        AIMessage(content="아무 일도 없었다."),
        AIMessage(content="그런 마법은 통하지 않는다."),
    ])
    state = agent.run_turn(agent.build_graph(llm), agent.start_game("테스터", "warrior"),
                           "보스 방으로 순간이동")

    assert tool_logs(state)[0]["result"]["success"] is False
    assert state["current_room"] == "entrance"


def test_llm_error_mid_turn_raises_and_syncs(game):
    """턴 도중 429가 나면 LLMError가 올라오고, sync_from_db로 Tool이 바꾼 위치를 반영할 수 있다."""
    llm = FakeLLM([
        tool_call("move_to_room", {"room_id": "crossroads"}, "c1"),
        Exception("429 RESOURCE_EXHAUSTED"),
    ])
    state = agent.start_game("테스터", "warrior")
    with pytest.raises(agent.LLMError, match="사용량 한도 초과"):
        agent.run_turn(agent.build_graph(llm), state, "갈림길로 간다")
    assert agent.sync_from_db(state)["current_room"] == "crossroads"


def test_finished_game_rejects_input(game):
    """game_over 이후 입력은 그래프를 실행하지 않고 안내만 한다."""
    state = agent.start_game("테스터", "warrior")
    state["phase"] = "game_over"
    llm = FakeLLM([])
    new_state = agent.run_turn(agent.build_graph(llm), state, "공격")
    assert llm.calls == 0
    assert isinstance(new_state["messages"][-2], HumanMessage)


# ── 콘솔 직업 선택 ────────────────────────────────────

@pytest.mark.parametrize("choice, expected", [
    ("1", "warrior"), ("2", "rogue"), ("3", "mage"),
    ("전사", "warrior"), ("도적", "rogue"), (" 마법사 ", "mage"), ("mage", "mage"),
    ("4", None), ("바드", None), ("", None),
])
def test_parse_class_choice(choice, expected):
    """번호 / 한국어 이름 / ID 모두로 직업을 고를 수 있다."""
    assert agent.parse_class_choice(choice, db.load_classes()) == expected
