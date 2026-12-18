"""주사위 패널 순수 함수(dice.py) 테스트. 실제 Tool을 주사위 값 고정으로 돌려 나온 결과를 사용한다."""

import db
import dice
import tools


def run(tool, **kwargs) -> dict:
    """Tool을 실행하고 agent의 tool_logs와 같은 모양의 로그 한 줄을 만든다."""
    return {"type": "tool", "round": 1, "tool": tool.name, "args": kwargs, "result": tool.invoke(kwargs)}


def in_bat_room() -> None:
    """박쥐(HP 6, AC 11, 공격 +2, 피해 1d4)가 있는 갈림길로 옮긴다."""
    db.set_current_room("crossroads")


# ── 공격 / 반격 ───────────────────────────────────────

def test_attack_hit(game, fix_rolls):
    """명중: 초록(good=True), 계산식, 피해 '주사위 + 보너스 = 최종', 박쥐가 죽어 반격 없음."""
    in_bat_room()
    fix_rolls(15, 5)
    rolls = dice.extract_rolls([run(tools.attack, target="박쥐")])

    assert len(rolls) == 1
    roll = rolls[0]
    assert roll["title"] == "⚔️ 공격: 동굴 박쥐 떼"
    assert roll["d20"] == 15 and roll["good"] is True and roll["result_text"] == "명중"
    assert dice.format_calc(roll) == "15 + 3(STR) = 18 vs AC 11"
    assert dice.format_damage(roll["damage"]) == "피해 1d8+3 → 5 + 3 = 8"
    assert roll["crit"] is None


def test_attack_miss_with_counterattack(game, fix_rolls):
    """빗나감(빨강) 뒤 몬스터 반격이 순서대로 나온다. 반격에 맞으면 플레이어에게 나쁜 결과라 빨강."""
    in_bat_room()
    fix_rolls(2, 15, 3)  # 공격 2+3=5 빗나감, 반격 15+2=17 명중, 피해 1d4=3
    attack, counter = dice.extract_rolls([run(tools.attack, target="박쥐")])

    assert attack["good"] is False and attack["result_text"] == "빗나감"
    assert attack["damage"] is None
    assert counter["title"] == "🛡️ 몬스터 반격: 동굴 박쥐 떼"
    assert dice.format_calc(counter) == "15 + 2(공격 보정) = 17 vs 내 AC 11"
    assert counter["good"] is False and counter["result_text"] == "피격"
    assert dice.format_damage(counter["damage"]) == "받은 피해 1d4 → 3 = 3"


def test_counterattack_dodged_is_good(game, fix_rolls):
    """반격을 피하면 초록(good=True), 피해 표시 없음."""
    in_bat_room()
    fix_rolls(2, 3)  # 공격 빗나감, 반격 3+2=5 < 11
    counter = dice.extract_rolls([run(tools.attack, target="박쥐")])[1]
    assert counter["good"] is True and counter["result_text"] == "회피"
    assert counter["damage"] is None


def test_natural_20_and_1(game, fix_rolls):
    """자연 20은 '⭐ 대성공', 자연 1은 '💥 대실패'로 표시한다."""
    in_bat_room()
    fix_rolls(1, 5)  # 자연 1 빗나감, 반격 빗나감
    nat1 = dice.extract_rolls([run(tools.attack, target="박쥐")])[0]
    assert nat1["crit"] == "💥 대실패" and nat1["good"] is False

    fix_rolls(20, 8)  # 자연 20 명중, 피해 8+3 → 박쥐 처치
    nat20 = dice.extract_rolls([run(tools.attack, target="박쥐")])[0]
    assert nat20["crit"] == "⭐ 대성공" and nat20["good"] is True


# ── 능력치 판정 / 함정 / 일반 주사위 / 아이템 ──────────

def test_skill_check_with_negative_bonus(game, fix_rolls):
    """능력치 판정: 음수 보정은 '- 1'로, 실패는 빨강."""
    fix_rolls(9)  # 전사 INT -1 → 8 < DC 12
    roll = dice.extract_rolls([run(tools.skill_check, stat="INT", dc=12)])[0]
    assert roll["title"] == "🎯 능력치 판정: INT"
    assert dice.format_calc(roll) == "9 - 1(INT) = 8 vs DC 12"
    assert roll["good"] is False and roll["result_text"] == "실패"


def test_trap_check(game, fix_rolls):
    """move_to_room의 함정 판정: 실패하면 받은 피해 주사위까지 표시."""
    db.set_current_room("crossroads")
    db.set_monster_hp("crossroads", 0)
    db.set_monster_hp("collapsed_tunnel", 0)
    fix_rolls(2, 5)  # DEX 2+1=3 < 12, 낙석 1d6=5
    roll = dice.extract_rolls([run(tools.move_to_room, room_id="collapsed_tunnel")])[0]

    assert roll["title"] == "🪤 함정 DEX 판정"
    assert dice.format_calc(roll) == "2 + 1(DEX) = 3 vs DC 12"
    assert roll["good"] is False
    assert dice.format_damage(roll["damage"]) == "받은 피해 1d6 → 5 = 5"


def test_roll_dice_plain(game, fix_rolls):
    """roll_dice는 성공/실패 없이 주사위 눈과 합계만 (good=None)."""
    fix_rolls(3, 5)
    roll = dice.extract_rolls([run(tools.roll_dice, expression="2d6+1")])[0]
    assert roll["title"] == "🎲 주사위: 2d6+1"
    assert roll["d20"] is None and roll["good"] is None
    assert dice.format_calc(roll) == "3 + 5 + 1 = 9"


def test_healing_item(game, fix_rolls):
    """치유 물약 사용은 회복 주사위로 표시."""
    db.set_hp(10)
    fix_rolls(4, 4)
    roll = dice.extract_rolls([run(tools.use_item, item_name="치유 물약")])[0]
    assert roll["title"] == "🧪 치유 물약"
    assert dice.format_damage(roll["damage"]) == "회복 2d4+2 → 4 + 4 + 2 = 10"


# ── 주사위 없는 턴 / 순서 / 기록 ───────────────────────

def test_no_dice_this_turn(game):
    """둘러보기, 의도 분류, 검증 로그, 실패한 Tool만 있으면 굴림 없음."""
    logs = [
        {"type": "intent", "input": "둘러본다", "intent": "조사", "method": "키워드"},
        run(tools.look_around),
        run(tools.attack, target="고블린"),  # 몬스터 없는 방 → 실패한 Tool은 건너뜀
        {"type": "verify", "attempt": 1, "problems": [], "action": "pass"},
    ]
    assert dice.extract_rolls(logs) == []
    assert dice.extract_rolls([]) == []


def test_multiple_rolls_in_order(game, fix_rolls):
    """한 턴에 여러 번 굴리면 일어난 순서대로: 함정 → 공격 → 반격."""
    db.set_current_room("crossroads")
    db.set_monster_hp("crossroads", 0)
    fix_rolls(15)  # 함정 DEX 15+1=16 ≥ 12 회피
    move = run(tools.move_to_room, room_id="collapsed_tunnel")
    fix_rolls(2, 14, 4)  # 공격 2+3=5 < AC 13 빗나감, 해골 반격 14+3=17 명중, 피해 1d8=4
    attack = run(tools.attack, target="해골")

    kinds = [roll["kind"] for roll in dice.extract_rolls([move, attack])]
    assert kinds == ["trap", "attack", "counter"]


def test_history_entry():
    """최근 기록 한 줄 요약: 턴 번호, 제목, d20 → 합계, 피해."""
    roll = {"kind": "attack", "title": "⚔️ 공격: 동굴 박쥐 떼", "d20": 15, "bonus": 3, "bonus_label": "STR",
            "total": 18, "target": 11, "target_label": "AC", "good": True, "result_text": "명중",
            "crit": None, "damage": {"label": "피해", "dice": "1d8+3", "rolls": [5], "bonus": 3, "total": 8},
            "rolls": [], "expression": ""}
    entry = dice.history_entry(roll, turn=3)
    assert entry == {"turn": 3, "title": "⚔️ 공격: 동굴 박쥐 떼", "summary": "d20 15 → 18 vs AC 11, 피해 8",
                     "result_text": "명중", "good": True, "crit": None}
