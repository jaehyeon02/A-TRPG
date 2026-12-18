"""서술 검증(verify_narration) 테스트: 가짜 LLM이 틀린 숫자를 쓰는 경우를 만들어 검증한다."""

from langchain_core.messages import AIMessage

import agent
import db
import verify
from tests.test_agent import FakeLLM, tool_call

# ── find_problems: 숫자 비교 규칙 (LLM 불필요) ─────────

ATTACK_LOG = [{
    "type": "tool", "tool": "attack", "args": {"target": "동굴 박쥐 떼"},
    "result": {"success": True, "target": "동굴 박쥐 떼", "d20": 15, "bonus": 3, "total": 18,
               "target_ac": 11, "hit": True, "damage_dice": "1d8+3", "damage_roll": [5],
               "damage_bonus": 3, "damage": 8, "monster_hp": 0, "monster_max_hp": 6,
               "monster_defeated": True},
}]


def problems(text: str) -> list[str]:
    """공격 1회 기록을 기준으로 서술의 숫자 오류를 찾는다 (현재 HP 24/24)."""
    return verify.find_problems(text, ATTACK_LOG, context_numbers={24}, context_texts=[])


def test_correct_numbers_pass():
    """Tool 결과와 같은 숫자만 쓰면 통과 (1d20, 피해 5+3=8 같은 형식 포함)."""
    assert problems("1d20을 굴려 (d20: 15+3=18, 명중) 박쥐에게 8 피해 (피해 5+3=8)! HP 24/24") == []


def test_wrong_damage_detected():
    """실제 피해 8인데 '9 피해'라고 쓰면 잡아낸다."""
    found = problems("박쥐에게 9 피해를 입혔다!")
    assert any("9 피해" in p and "피해 값" in p for p in found)


def test_wrong_d20_detected():
    """d20이 15인데 18이라고 쓰면 잡아낸다 (18이 total로 기록에 있어도 d20 항목으로 비교)."""
    found = problems("(d20: 18+3=21, 명중)")
    assert any("d20" in p for p in found)


def test_wrong_hp_detected():
    """HP 옆 숫자는 HP 관련 값이어야 한다 (18은 total이라 기록에 있지만 HP는 아님)."""
    found = problems("당신의 HP 18이 남았다.")
    assert any("HP 18" in p for p in found)


def test_unknown_number_detected():
    """기록 어디에도 없는 숫자는 잡아낸다."""
    assert any("'42'" in p for p in problems("박쥐 42마리가 날아든다!"))


def test_player_input_numbers_allowed():
    """플레이어 입력에 있던 숫자는 거절 서술에서 다시 써도 된다."""
    assert verify.find_problems("HP를 999로 만들 수는 없습니다.", [], set(), ["HP 999로 채워줘"]) == []


# ── 그래프 흐름: 가짜 LLM이 틀린 숫자를 쓰는 경우 ─────

def attack_turn(fix_rolls, narrations: list[str], hp: int | None = None, rolls=(15, 5)):
    """박쥐 방에서 공격 1턴을 진행한다.

    기본 주사위: 공격 d20=15(명중), 데미지 주사위 5 → 5+3=8 피해로 박쥐(HP 6) 처치.
    narrations: narrate 단계에서 가짜 LLM이 차례로 내놓을 서술들.
    """
    state = agent.start_game("테스터", "warrior")
    db.set_current_room("crossroads")
    db.update_game_state(phase="combat")
    state.update(current_room="crossroads", phase="combat")
    if hp is not None:
        db.set_hp(hp)
    fix_rolls(*rolls)

    llm = FakeLLM(
        [tool_call("attack", {"target": "박쥐"}, "c1"), AIMessage(content="박쥐를 베었다.")]
        + [AIMessage(content=text) for text in narrations]
    )
    return agent.run_turn(agent.build_graph(llm), state, "박쥐를 공격한다"), llm


def verify_logs(state) -> list[dict]:
    """state에서 서술 검증 로그만 골라낸다."""
    return [log for log in state["tool_logs"] if log["type"] == "verify"]


def test_narration_passes_first_time(game, fix_rolls):
    """숫자가 맞으면 한 번에 통과: '✅ 서술 검증 통과', LLM 3회."""
    state, llm = attack_turn(fix_rolls, ["검이 박쥐를 갈랐다 (d20: 15+3=18, 피해 5+3=8)!"])
    logs = verify_logs(state)
    assert [log["action"] for log in logs] == ["pass"]
    assert agent.verify_label(logs[0]) == "✅ 서술 검증 통과"
    assert state["llm_calls"] == 3


def test_wrong_narration_retried_once(game, fix_rolls):
    """틀린 숫자 → 오류를 알려주고 narrate 1번 다시 실행 → 고친 서술이 남는다."""
    wrong = "검이 박쥐를 갈랐다! 9 피해!"
    fixed = "검이 박쥐를 갈랐다! 8 피해 (피해 5+3=8)!"
    state, llm = attack_turn(fix_rolls, [wrong, fixed])

    logs = verify_logs(state)
    assert [log["action"] for log in logs] == ["retry", "pass"]
    assert agent.verify_label(logs[0]).startswith("🔁 서술 수정 1회")
    assert any("9 피해" in p for p in logs[0]["problems"])
    # 다시 쓸 때 LLM에게 틀린 부분이 전달됐는지
    assert "9 피해" in llm.inputs[-1][-1].content
    # 최종 기록에는 고친 서술만 남음
    texts = [m.content for m in state["messages"]]
    assert texts[-1] == fixed and wrong not in texts
    assert state["llm_calls"] == 4


def test_wrong_twice_falls_back_to_summary(game, fix_rolls):
    """다시 써도 틀리면 Tool 결과 요약 문장으로 대체한다."""
    state, llm = attack_turn(fix_rolls, ["9 피해!", "이번엔 12 피해!"])

    logs = verify_logs(state)
    assert [log["action"] for log in logs] == ["retry", "fallback"]
    final = state["messages"][-1].content
    assert final.startswith("📋")
    assert "8 피해" in final and "12" not in final
    assert verify.find_problems(final, state["tool_logs"], {24}, []) == []  # 요약은 숫자가 정확함


def test_fallback_keeps_ending_banner(game, fix_rolls):
    """엔딩 서술이 계속 틀려 요약으로 대체돼도 게임 오버 배너는 남는다."""
    # HP 1에서 공격 빗나감(d20=1) → 박쥐 반격 명중(d20=20) → 피해 4 → HP 0
    state, llm = attack_turn(fix_rolls, ["77 피해!", "88 피해!"], hp=1, rolls=(1, 20, 4))

    assert state["phase"] == "game_over"
    assert [log["action"] for log in verify_logs(state)] == ["retry", "fallback"]
    assert state["messages"][-1].content.endswith("**💀 게임 오버**")
