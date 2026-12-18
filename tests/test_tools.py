"""tools.py의 정상/예외 동작 테스트."""

import random

import db
import tools


def call(tool, **kwargs) -> dict:
    """LangChain Tool을 실제 Agent와 같은 방식(invoke)으로 호출한다."""
    return tool.invoke(kwargs)


# ── roll_dice ─────────────────────────────────────────

def test_roll_dice_range():
    """[필수 1] 1d20+3 결과는 항상 4~23 범위."""
    random.seed(42)
    for _ in range(200):
        result = call(tools.roll_dice, expression="1d20+3")
        assert result["success"] is True
        assert 4 <= result["total"] <= 23


def test_roll_dice_multiple_dice(fix_rolls):
    """2d6-1은 주사위 두 개 합에서 1을 뺀다."""
    fix_rolls(3, 5)
    result = call(tools.roll_dice, expression="2d6-1")
    assert result["rolls"] == [3, 5]
    assert result["total"] == 7


def test_roll_dice_invalid_expression():
    """[필수 2] 잘못된 식은 예외 대신 에러 dict를 반환."""
    for bad in ["abc", "d", "1d1", "0d6", "1d20+", "999d6", ""]:
        result = call(tools.roll_dice, expression=bad)
        assert result["success"] is False
        assert "error" in result


# ── skill_check ───────────────────────────────────────

def test_skill_check_pass_and_fail(game, fix_rolls):
    """전사 STR +3: 9+3=12는 DC 12 성공, 8+3=11은 실패."""
    fix_rolls(9)
    assert call(tools.skill_check, stat="STR", dc=12)["passed"] is True
    fix_rolls(8)
    assert call(tools.skill_check, stat="힘", dc=12)["passed"] is False


def test_skill_check_invalid_stat(game):
    """없는 능력치는 거절."""
    result = call(tools.skill_check, stat="LUCK", dc=10)
    assert result["success"] is False


# ── update_hp ─────────────────────────────────────────

def test_update_hp_clamped(game):
    """HP는 0 미만, 최대치 초과로 가지 않는다."""
    result = call(tools.update_hp, amount=-999)
    assert result["hp_after"] == 0
    assert result["is_dead"] is True

    result = call(tools.update_hp, amount=999)
    assert result["hp_after"] == game["max_hp"]


# ── use_item ──────────────────────────────────────────

def test_use_item_not_in_inventory(game):
    """[필수 4] 인벤토리에 없는 아이템은 거절."""
    result = call(tools.use_item, item_name="화염병")  # 전사는 화염병이 없음
    assert result["success"] is False
    assert db.get_character()["inventory"] == game["inventory"]  # 인벤토리 변화 없음


def test_use_item_unknown_name(game):
    """세상에 없는 아이템(치트 시도)도 거절."""
    result = call(tools.use_item, item_name="전설의 무적 검")
    assert result["success"] is False


def test_use_healing_potion(game, fix_rolls):
    """치유 물약(2d4+2): 회복 후 물약 1개 소모, 최대 HP를 넘지 않음."""
    db.set_hp(10)
    fix_rolls(4, 4)  # 4+4+2 = 10 회복
    result = call(tools.use_item, item_name="치유 물약")
    assert result["success"] is True
    assert result["hp_after"] == 20
    assert db.get_character()["inventory"]["healing_potion"] == 1


# ── move_to_room ──────────────────────────────────────

def test_move_to_unconnected_room(game):
    """[필수 5] 연결되지 않은 방(입구 → 숙소)으로는 이동 거절."""
    result = call(tools.move_to_room, room_id="barracks")
    assert result["success"] is False
    assert db.get_character()["current_room"] == "entrance"


def test_move_to_connected_room_by_name(game):
    """연결된 방은 한국어 이름으로도 이동 가능, 몬스터 정보가 함께 온다."""
    result = call(tools.move_to_room, room_id="갱도 갈림길")
    assert result["success"] is True
    assert result["monster"]["name"] == "동굴 박쥐 떼"
    assert db.get_character()["current_room"] == "crossroads"


def test_cannot_move_during_combat(game):
    """살아 있는 몬스터가 있는 방에서는 이동 불가."""
    db.set_current_room("crossroads")
    result = call(tools.move_to_room, room_id="entrance")
    assert result["success"] is False


def test_locked_room_needs_key(game):
    """열쇠 없이 보스 방에 들어갈 수 없고, 열쇠가 있으면 들어갈 수 있다."""
    db.set_current_room("collapsed_tunnel")
    db.set_monster_hp("collapsed_tunnel", 0)

    assert call(tools.move_to_room, room_id="deep_chamber")["success"] is False
    db.add_item("rusty_key")
    assert call(tools.move_to_room, room_id="deep_chamber")["success"] is True


def test_trap_triggers_once(game, fix_rolls):
    """무너진 갱도 낙석 함정: 실패하면 피해, 두 번째 방문엔 발동 안 함."""
    db.set_current_room("crossroads")
    db.set_monster_hp("crossroads", 0)
    fix_rolls(2, 5)  # DEX 판정 2+1=3 < 12 실패, 피해 1d6 = 5
    result = call(tools.move_to_room, room_id="collapsed_tunnel")
    assert result["trap"]["passed"] is False
    assert db.get_character()["hp"] == game["max_hp"] - 5

    db.set_monster_hp("collapsed_tunnel", 0)
    call(tools.move_to_room, room_id="crossroads")
    result = call(tools.move_to_room, room_id="collapsed_tunnel")
    assert "trap" not in result


# ── attack ────────────────────────────────────────────

def test_attack_kills_monster(game, fix_rolls):
    """명중 + 충분한 데미지면 몬스터가 쓰러지고 반격이 없다."""
    db.set_current_room("crossroads")  # 박쥐 HP 6, AC 11
    fix_rolls(15, 8)  # 명중 15+3=18, 데미지 1d8+3 = 11
    result = call(tools.attack, target="박쥐")
    assert result["hit"] is True
    assert result["damage_roll"] == [8]
    assert result["damage_bonus"] == 3            # 전사 1d8+3
    assert result["damage"] == sum(result["damage_roll"]) + result["damage_bonus"]
    assert result["monster_defeated"] is True
    assert "counterattack" not in result
    assert db.get_monster("crossroads")["alive"] is False


def test_attack_miss_and_counterattack(game, fix_rolls):
    """빗나가면 몬스터가 반격해 HP가 줄어든다."""
    db.set_current_room("crossroads")
    fix_rolls(1, 20, 3)  # 공격 빗나감, 박쥐 반격 명중, 데미지 1d4 = 3
    result = call(tools.attack, target="동굴 박쥐 떼")
    assert result["hit"] is False
    assert result["counterattack"]["hit"] is True
    assert db.get_character()["hp"] == game["max_hp"] - 3


def test_attack_without_monster(game):
    """몬스터가 없는 방에서 공격하면 거절."""
    result = call(tools.attack, target="고블린")
    assert result["success"] is False


# ── pick_up_item / look_around ────────────────────────

def test_pick_up_item(game):
    """바닥 아이템을 주우면 인벤토리로 옮겨지고, 두 번은 못 줍는다."""
    assert call(tools.pick_up_item, item_name="횃불")["success"] is True
    assert db.get_character()["inventory"]["torch"] == 2
    assert call(tools.pick_up_item, item_name="횃불")["success"] is False


def test_pick_up_blocked_by_monster(game):
    """몬스터가 살아 있으면 아이템을 주울 수 없다."""
    db.set_current_room("barracks")
    assert call(tools.pick_up_item, item_name="녹슨 열쇠")["success"] is False


def test_look_around(game):
    """둘러보기는 연결된 방과 바닥 아이템을 알려준다."""
    result = call(tools.look_around)
    assert result["connected_rooms"] == {"crossroads": "갱도 갈림길"}
    assert result["items_here"] == ["횃불"]


# ── 공통 예외 처리 ────────────────────────────────────

def test_tools_without_character(tmp_path, monkeypatch):
    """캐릭터가 없을 때(빈 DB)도 예외 없이 에러 dict를 반환."""
    import config
    monkeypatch.setattr(config, "DB_PATH", tmp_path / "empty.db")
    for tool, args in [(tools.get_character, {}), (tools.attack, {"target": "x"}),
                       (tools.look_around, {}), (tools.update_hp, {"amount": 1})]:
        result = tool.invoke(args)
        assert result["success"] is False


# ── 자연 20 / 자연 1 규칙 ─────────────────────────────

def test_d20_success_rule():
    """자연 20은 합계가 모자라도 성공, 자연 1은 합계가 넘쳐도 실패, 나머지는 합계로 판단."""
    assert tools.d20_success(20, 23, 30) is True
    assert tools.d20_success(1, 4, 2) is False
    assert tools.d20_success(10, 13, 13) is True
    assert tools.d20_success(10, 12, 13) is False


def test_skill_check_natural_20_and_1(game, fix_rolls):
    """능력치 판정: 20+3=23 < DC 30이어도 자연 20이면 성공, 1+3=4 ≥ DC 2여도 자연 1이면 실패."""
    fix_rolls(20)
    assert call(tools.skill_check, stat="STR", dc=30)["passed"] is True
    fix_rolls(1)
    assert call(tools.skill_check, stat="STR", dc=2)["passed"] is False


def patch_bat(monkeypatch, **changes) -> None:
    """박쥐(cave_bat) 데이터의 일부 값을 테스트용으로 바꾼다 (AC, 공격 보정 등)."""
    original = db.load_monsters

    def patched() -> dict:
        monsters = original()
        monsters["cave_bat"].update(changes)
        return monsters
    monkeypatch.setattr(db, "load_monsters", patched)


def test_attack_natural_20_hits_any_ac(game, fix_rolls, monkeypatch):
    """AC 30인 박쥐도 자연 20이면 명중."""
    patch_bat(monkeypatch, ac=30)
    db.set_current_room("crossroads")
    fix_rolls(20, 8)
    result = call(tools.attack, target="박쥐")
    assert result["total"] < result["target_ac"] and result["hit"] is True


def test_attack_natural_1_always_misses(game, fix_rolls, monkeypatch):
    """AC 2인 박쥐에게도 자연 1이면 빗나감. 반격도 자연 1이면 공격 보정이 커도 빗나감."""
    patch_bat(monkeypatch, ac=2, attack_bonus=30)
    db.set_current_room("crossroads")
    fix_rolls(1, 1)  # 내 공격 자연 1, 박쥐 반격 자연 1 (1+30=31 ≥ 내 AC 11이지만 실패)
    result = call(tools.attack, target="박쥐")
    assert result["total"] >= result["target_ac"] and result["hit"] is False
    assert result["counterattack"]["total"] >= result["counterattack"]["player_ac"]
    assert result["counterattack"]["hit"] is False


def test_counterattack_natural_20_always_hits(game, fix_rolls, monkeypatch):
    """반격: 공격 보정 -30이어도 자연 20이면 명중."""
    patch_bat(monkeypatch, attack_bonus=-30)
    db.set_current_room("crossroads")
    fix_rolls(2, 20, 3)  # 내 공격 빗나감, 박쥐 반격 자연 20, 피해 3
    counter = call(tools.attack, target="박쥐")["counterattack"]
    assert counter["total"] < counter["player_ac"] and counter["hit"] is True


def test_trap_natural_20_and_1(game, fix_rolls, monkeypatch):
    """함정 DEX 판정에도 같은 규칙: DC 30이어도 자연 20이면 회피."""
    original = db.load_scenario

    def hard_trap() -> dict:
        scenario = original()
        scenario["rooms"]["collapsed_tunnel"]["trap"]["dc"] = 30
        return scenario
    monkeypatch.setattr(db, "load_scenario", hard_trap)
    db.set_current_room("crossroads")
    db.set_monster_hp("crossroads", 0)
    fix_rolls(20)
    assert call(tools.move_to_room, room_id="collapsed_tunnel")["trap"]["passed"] is True
