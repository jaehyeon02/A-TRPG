"""GM Agent가 골라서 호출하는 Tool 모음.

규칙
- 모든 랜덤 값(주사위)은 여기 Python 코드에서 만든다. LLM은 숫자를 지어내지 않는다.
- 모든 Tool은 dict를 반환하고, 실패해도 예외를 밖으로 던지지 않는다.
  성공: {"success": True, ...}, 실패: {"success": False, "error": "이유"}
"""

import functools
import random
import re

from langchain_core.tools import tool

import config
import db

STAT_NAMES = {"STR", "DEX", "INT"}
# LLM이 한국어로 능력치를 넘겨도 알아듣도록
STAT_ALIASES = {"힘": "STR", "민첩": "DEX", "지능": "INT"}

DICE_PATTERN = re.compile(r"^(\d*)d(\d+)([+-]\d+)?$")


# ── 내부 도우미 함수 (Tool 아님) ──────────────────────


def safe_tool(func):
    """Tool 함수에서 예상 못 한 예외가 나도 에러 dict로 바꿔 반환하게 감싼다."""
    @functools.wraps(func)
    def wrapper(*args, **kwargs) -> dict:
        try:
            return func(*args, **kwargs)
        except Exception as e:  # 어떤 에러든 프로그램이 죽지 않도록
            return {"success": False, "error": f"Tool 실행 중 오류: {e}"}
    return wrapper


def fail(message: str, **extra) -> dict:
    """실패 결과 dict를 만든다."""
    return {"success": False, "error": message, **extra}


def roll(expression: str) -> dict:
    """주사위 식("2d6+1" 등)을 굴려 결과 dict를 반환한다. 잘못된 식이면 에러 dict."""
    if not isinstance(expression, str):
        return fail("주사위 식은 문자열이어야 합니다.")
    text = expression.replace(" ", "").lower()
    match = DICE_PATTERN.match(text)
    if not match:
        return fail(f"잘못된 주사위 식입니다: '{expression}' (예: 1d20+3, 2d6)")

    count = int(match.group(1) or 1)
    sides = int(match.group(2))
    modifier = int(match.group(3) or 0)
    if not 1 <= count <= config.MAX_DICE_COUNT:
        return fail(f"주사위 개수는 1~{config.MAX_DICE_COUNT}개여야 합니다.")
    if not 2 <= sides <= config.MAX_DICE_SIDES:
        return fail(f"주사위 면 수는 2~{config.MAX_DICE_SIDES}이어야 합니다.")

    rolls = [random.randint(1, sides) for _ in range(count)]
    return {
        "success": True,
        "expression": text,
        "rolls": rolls,
        "modifier": modifier,
        "total": sum(rolls) + modifier,
    }


def d20_success(d20: int, total: int, target: int) -> bool:
    """d20 판정 성공 여부. 자연 20은 무조건 성공, 자연 1은 무조건 실패, 그 외엔 합계 >= 목표값."""
    if d20 == 20:
        return True
    if d20 == 1:
        return False
    return total >= target


def find_id(name: str, candidates: dict) -> str | None:
    """ID 또는 한국어 이름(일부만 써도 됨)으로 candidates에서 ID를 찾는다."""
    key = (name or "").strip().lower()
    if not key:
        return None
    if key in candidates:
        return key
    for cid, info in candidates.items():
        if info["name"] == key:
            return cid
    for cid, info in candidates.items():
        if key in info["name"] or info["name"] in key:
            return cid
    return None


def need_character() -> dict | None:
    """현재 캐릭터를 반환한다. 아직 없으면 None."""
    return db.get_character()


def damage_player(amount: int) -> dict:
    """플레이어 HP를 amount만큼 깎고(0 미만 방지) 결과를 반환한다."""
    char = db.get_character()
    new_hp = max(0, char["hp"] - amount)
    db.set_hp(new_hp)
    return {"damage": amount, "hp_before": char["hp"], "hp_after": new_hp, "is_dead": new_hp == 0}


def in_combat_with(room_id: str) -> dict | None:
    """방에 살아 있는 몬스터가 있으면 그 정보를, 없으면 None을 반환한다."""
    monster = db.get_monster(room_id)
    if monster and monster["alive"]:
        return monster
    return None


# ── Tool 정의 ─────────────────────────────────────────


@tool
@safe_tool
def roll_dice(expression: str) -> dict:
    """주사위를 굴린다. 일반적인 무작위 결과가 필요할 때 사용한다.

    Args:
        expression: 주사위 식. 예) "1d20", "1d20+3", "2d6-1"
    """
    return roll(expression)


@tool
@safe_tool
def skill_check(stat: str, dc: int) -> dict:
    """현재 캐릭터의 능력치로 판정한다 (1d20 + 능력치 보정 >= DC 이면 성공, 자연 20은 무조건 성공, 자연 1은 무조건 실패).

    Args:
        stat: 능력치. "STR"(힘), "DEX"(민첩), "INT"(지능) 중 하나
        dc: 난이도. 쉬움 8, 보통 12, 어려움 15, 매우 어려움 18 정도
    """
    char = need_character()
    if char is None:
        return fail("캐릭터가 없습니다. 먼저 게임을 시작하세요.")

    stat_key = STAT_ALIASES.get(str(stat).strip(), str(stat).strip().upper())
    if stat_key not in STAT_NAMES:
        return fail(f"알 수 없는 능력치: '{stat}' (STR, DEX, INT 중 선택)")
    try:
        dc = int(dc)
    except (TypeError, ValueError):
        return fail(f"DC는 정수여야 합니다: '{dc}'")
    if not 1 <= dc <= config.MAX_DC:
        return fail(f"DC는 1~{config.MAX_DC} 사이여야 합니다.")

    bonus = char["stats"][stat_key]
    d20 = random.randint(1, 20)
    total = d20 + bonus
    return {
        "success": True,
        "stat": stat_key,
        "dc": dc,
        "d20": d20,
        "bonus": bonus,
        "total": total,
        "passed": d20_success(d20, total, dc),
    }


@tool
@safe_tool
def get_character() -> dict:
    """현재 캐릭터의 HP, 능력치, 인벤토리, 위치, 게임 단계를 조회한다."""
    char = need_character()
    if char is None:
        return fail("캐릭터가 없습니다. 먼저 게임을 시작하세요.")

    items = db.load_items()
    rooms = db.load_scenario()["rooms"]
    return {
        "success": True,
        **char,
        "room_name": rooms[char["current_room"]]["name"],
        # LLM이 읽기 쉽게 아이템 이름도 함께
        "inventory": {items[i]["name"]: qty for i, qty in char["inventory"].items()},
        "phase": db.get_game_state()["phase"],
    }


@tool
@safe_tool
def update_hp(amount: int) -> dict:
    """캐릭터 HP를 늘리거나 줄인다. 함정 피해 등 다른 Tool이 처리하지 않는 HP 변화에만 사용한다.

    Args:
        amount: 변화량. 회복은 양수, 피해는 음수 (예: -4)
    """
    char = need_character()
    if char is None:
        return fail("캐릭터가 없습니다. 먼저 게임을 시작하세요.")
    try:
        amount = int(amount)
    except (TypeError, ValueError):
        return fail(f"amount는 정수여야 합니다: '{amount}'")

    # 0 미만, 최대 HP 초과 방지
    new_hp = max(0, min(char["max_hp"], char["hp"] + amount))
    db.set_hp(new_hp)
    return {
        "success": True,
        "requested": amount,
        "applied": new_hp - char["hp"],
        "hp_before": char["hp"],
        "hp_after": new_hp,
        "max_hp": char["max_hp"],
        "is_dead": new_hp == 0,
    }


@tool
@safe_tool
def use_item(item_name: str) -> dict:
    """인벤토리의 아이템을 사용한다. 가지고 있지 않으면 거절된다.

    Args:
        item_name: 아이템 이름 또는 ID. 예) "치유 물약", "화염병"
    """
    char = need_character()
    if char is None:
        return fail("캐릭터가 없습니다. 먼저 게임을 시작하세요.")

    all_items = db.load_items()
    owned = {i: all_items[i] for i in char["inventory"] if i in all_items}
    item_id = find_id(item_name, owned)
    if item_id is None:
        return fail(f"인벤토리에 '{item_name}'이(가) 없습니다.",
                    inventory=[all_items[i]["name"] for i in owned])

    item = all_items[item_id]
    room_id = char["current_room"]
    result = {"success": True, "item": item["name"], "type": item["type"]}

    if item["type"] == "heal":
        dice = roll(item["effect"])
        new_hp = min(char["max_hp"], char["hp"] + dice["total"])
        db.set_hp(new_hp)
        result.update(effect=item["effect"], roll=dice["rolls"], roll_bonus=dice["modifier"],
                      roll_total=dice["total"], healed=new_hp - char["hp"],
                      hp_before=char["hp"], hp_after=new_hp)

    elif item["type"] == "damage":
        monster = in_combat_with(room_id)
        if monster is None:
            return fail("이 방에는 공격할 몬스터가 없습니다.")
        dice = roll(item["effect"])
        new_hp = max(0, monster["hp"] - dice["total"])
        db.set_monster_hp(room_id, new_hp)
        result.update(target=monster["name"], effect=item["effect"], roll=dice["rolls"],
                      roll_bonus=dice["modifier"], damage=dice["total"],
                      monster_hp=new_hp, monster_defeated=new_hp == 0)

    elif item["type"] == "escape":
        monster = in_combat_with(room_id)
        if monster is None:
            return fail("도망칠 상대가 없습니다. 연막탄은 전투 중에만 쓸 수 있습니다.")
        # 들어온 방향(첫 번째 연결 방)으로 후퇴
        back_room = db.load_scenario()["rooms"][room_id]["connections"][0]
        db.set_current_room(back_room)
        db.update_game_state(phase="exploration", combat_turn=0)
        result.update(escaped_from=monster["name"], moved_to=back_room)

    else:
        # 횃불, 밧줄, 열쇠 등: 효과는 GM이 서술로 처리, 소모하지 않음
        result.update(description=item["description"])

    if item["consumable"]:
        db.remove_item(item_id)
    result["consumed"] = item["consumable"]
    return result


@tool
@safe_tool
def move_to_room(room_id: str) -> dict:
    """현재 방과 연결된 방으로 이동한다. 함정이 있는 방이면 자동으로 DEX 판정을 한다.

    Args:
        room_id: 이동할 방의 ID 또는 이름. 예) "crossroads", "갱도 갈림길"
    """
    char = need_character()
    if char is None:
        return fail("캐릭터가 없습니다. 먼저 게임을 시작하세요.")

    rooms = db.load_scenario()["rooms"]
    current = char["current_room"]
    target = find_id(room_id, rooms)
    connected = {r: rooms[r]["name"] for r in rooms[current]["connections"]}

    if target is None:
        return fail(f"'{room_id}'라는 방은 없습니다.", connected_rooms=connected)
    if target == current:
        return fail("이미 그 방에 있습니다.")
    if target not in connected:
        return fail(f"'{rooms[target]['name']}'은(는) 현재 방과 연결되어 있지 않습니다.",
                    connected_rooms=connected)

    monster = in_combat_with(current)
    if monster:
        return fail(f"{monster['name']}와(과) 전투 중이라 이동할 수 없습니다. 쓰러뜨리거나 연막탄으로 도망치세요.")

    required = rooms[target]["required_item"]
    if required and required not in char["inventory"]:
        item_name = db.load_items()[required]["name"]
        return fail(f"'{rooms[target]['name']}'의 문이 잠겨 있습니다. {item_name}이(가) 필요합니다.")

    db.set_current_room(target)
    result = {"success": True, "moved_from": current, "moved_to": target,
              "room_name": rooms[target]["name"], "description": rooms[target]["description"]}

    # 처음 밟는 함정이면 DEX 판정
    trap = rooms[target]["trap"]
    if trap and not db.get_room_state(target)["trap_done"]:
        db.mark_trap_done(target)
        bonus = char["stats"][trap["stat"]]
        d20 = random.randint(1, 20)
        passed = d20_success(d20, d20 + bonus, trap["dc"])
        trap_result = {"description": trap["description"], "stat": trap["stat"], "dc": trap["dc"],
                       "d20": d20, "bonus": bonus, "total": d20 + bonus, "passed": passed}
        if not passed:
            dice = roll(trap["damage"])
            trap_result.update(damage_player(dice["total"]))
            trap_result.update(damage_dice=trap["damage"], damage_roll=dice["rolls"],
                               damage_bonus=dice["modifier"])
        result["trap"] = trap_result

    monster = in_combat_with(target)
    if monster:
        result["monster"] = {"name": monster["name"], "hp": monster["hp"],
                             "description": monster["description"]}
    return result


@tool
@safe_tool
def attack(target: str) -> dict:
    """현재 방의 몬스터를 공격한다. 명중 판정, 데미지, 몬스터의 반격까지 한 번에 처리한다.

    Args:
        target: 공격할 몬스터 이름. 예) "고블린 광부"
    """
    char = need_character()
    if char is None:
        return fail("캐릭터가 없습니다. 먼저 게임을 시작하세요.")

    room_id = char["current_room"]
    monster = in_combat_with(room_id)
    if monster is None:
        return fail("이 방에는 공격할 몬스터가 없습니다.")
    if target and find_id(target, {monster["monster_id"]: monster}) is None:
        return fail(f"'{target}'은(는) 여기 없습니다. 이 방의 몬스터: {monster['name']}")

    job = db.load_classes()[char["class_id"]]
    bonus = char["stats"][job["attack_stat"]]
    d20 = random.randint(1, 20)
    hit = d20_success(d20, d20 + bonus, monster["ac"])
    result = {"success": True, "target": monster["name"], "attack_stat": job["attack_stat"],
              "d20": d20, "bonus": bonus, "total": d20 + bonus, "target_ac": monster["ac"], "hit": hit}

    monster_hp = monster["hp"]
    if hit:
        dice = roll(job["damage"])
        monster_hp = max(0, monster_hp - dice["total"])
        db.set_monster_hp(room_id, monster_hp)
        # 데미지 주사위 합 + 보너스 = 최종 데미지 (예: 1d8+3 → [5] + 3 = 8)
        result.update(damage_dice=job["damage"], damage_roll=dice["rolls"],
                      damage_bonus=dice["modifier"], damage=dice["total"])
    result.update(monster_hp=monster_hp, monster_max_hp=monster["max_hp"],
                  monster_defeated=monster_hp == 0)

    # 살아남은 몬스터는 반격
    if monster_hp > 0:
        player_ac = config.PLAYER_BASE_AC + char["stats"]["DEX"]
        m_d20 = random.randint(1, 20)
        m_hit = d20_success(m_d20, m_d20 + monster["attack_bonus"], player_ac)
        counter = {"d20": m_d20, "bonus": monster["attack_bonus"],
                   "total": m_d20 + monster["attack_bonus"], "player_ac": player_ac, "hit": m_hit}
        if m_hit:
            dice = roll(monster["damage"])
            counter.update(damage_player(dice["total"]))
            counter.update(damage_dice=monster["damage"], damage_roll=dice["rolls"],
                           damage_bonus=dice["modifier"])
        result["counterattack"] = counter
    return result


@tool
@safe_tool
def pick_up_item(item_name: str) -> dict:
    """현재 방 바닥에 있는 아이템을 주워 인벤토리에 넣는다. 몬스터가 살아 있으면 주울 수 없다.

    Args:
        item_name: 주울 아이템 이름 또는 ID. 예) "녹슨 열쇠"
    """
    char = need_character()
    if char is None:
        return fail("캐릭터가 없습니다. 먼저 게임을 시작하세요.")

    room_id = char["current_room"]
    all_items = db.load_items()
    on_floor = {i: all_items[i] for i in db.get_room_items(room_id)}
    item_id = find_id(item_name, on_floor)
    if item_id is None:
        return fail(f"이 방에 '{item_name}'은(는) 없습니다.",
                    items_here=[i["name"] for i in on_floor.values()])

    monster = in_combat_with(room_id)
    if monster:
        return fail(f"{monster['name']}이(가) 막고 있어 주울 수 없습니다.")

    db.take_room_item(room_id, item_id)
    return {"success": True, "item": all_items[item_id]["name"],
            "description": all_items[item_id]["description"]}


@tool
@safe_tool
def look_around() -> dict:
    """현재 방을 둘러본다. 방 설명, 연결된 방, 몬스터, 바닥 아이템을 알려준다."""
    char = need_character()
    if char is None:
        return fail("캐릭터가 없습니다. 먼저 게임을 시작하세요.")

    rooms = db.load_scenario()["rooms"]
    all_items = db.load_items()
    room_id = char["current_room"]
    room = rooms[room_id]

    monster = in_combat_with(room_id)
    return {
        "success": True,
        "room_id": room_id,
        "room_name": room["name"],
        "description": room["description"],
        "connected_rooms": {r: rooms[r]["name"] for r in room["connections"]},
        "locked_rooms": [rooms[r]["name"] for r in room["connections"]
                         if rooms[r]["required_item"] and rooms[r]["required_item"] not in char["inventory"]],
        "monster": ({"name": monster["name"], "hp": monster["hp"], "max_hp": monster["max_hp"],
                     "description": monster["description"]} if monster else None),
        "items_here": [all_items[i]["name"] for i in db.get_room_items(room_id)],
    }


# agent.py에서 LLM에 바인딩할 Tool 목록
ALL_TOOLS = [roll_dice, skill_check, get_character, update_hp, use_item,
             move_to_room, attack, pick_up_item, look_around]
