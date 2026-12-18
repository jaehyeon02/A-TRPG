"""주사위 패널용 순수 함수: 이번 턴 tool_logs에서 주사위 결과만 뽑아 화면에 보여줄 형태로 만든다.

DB나 Streamlit을 쓰지 않으므로 테스트하기 쉽다.

굴림 하나(roll dict)의 모양
{
    "kind": "attack" | "counter" | "trap" | "skill" | "dice" | "item",
    "title": "⚔️ 공격: 동굴 박쥐 떼",
    "d20": 12 또는 None,         # d20 판정이 아니면 None (roll_dice, 아이템)
    "bonus": 3, "bonus_label": "INT",
    "total": 15,
    "target": 11 또는 None, "target_label": "AC" | "DC" | "내 AC",
    "good": True / False / None, # 플레이어에게 좋은 결과면 True(초록), 나쁘면 False(빨강), 판정 아님 None
    "result_text": "명중",
    "crit": "⭐ 대성공" | "💥 대실패" | None,   # 자연 20 / 자연 1 (표시만, 규칙은 그대로)
    "damage": {"label": "피해", "dice": "1d8+3", "rolls": [5], "bonus": 3, "total": 8} 또는 None,
    "rolls": [3, 5],             # roll_dice처럼 d20 판정이 아닌 굴림의 주사위 눈
    "expression": "2d6+1",
}
"""

NO_ROLL_MESSAGE = "이번 턴엔 주사위를 굴리지 않았어요"


def crit_label(d20: int | None) -> str | None:
    """자연 20이면 대성공, 자연 1이면 대실패 표시를 돌려준다."""
    if d20 == 20:
        return "⭐ 대성공"
    if d20 == 1:
        return "💥 대실패"
    return None


def make_damage(label: str, source: dict, dice_key: str = "damage_dice", rolls_key: str = "damage_roll",
                bonus_key: str = "damage_bonus", total_key: str = "damage") -> dict | None:
    """결과 dict에서 피해(또는 회복) 주사위 정보를 꺼낸다. 주사위 눈 기록이 없으면 None."""
    if rolls_key not in source:
        return None
    return {"label": label, "dice": source.get(dice_key, ""), "rolls": source[rolls_key],
            "bonus": source.get(bonus_key, 0), "total": source.get(total_key, 0)}


def d20_roll(kind: str, title: str, data: dict, bonus_label: str, target_key: str,
             target_label: str, good: bool, result_text: str, damage: dict | None = None) -> dict:
    """d20 판정 하나를 패널용 dict로 만든다."""
    return {
        "kind": kind, "title": title,
        "d20": data["d20"], "bonus": data["bonus"], "bonus_label": bonus_label,
        "total": data["total"], "target": data[target_key], "target_label": target_label,
        "good": good, "result_text": result_text, "crit": crit_label(data["d20"]),
        "damage": damage, "rolls": [], "expression": "",
    }


def plain_roll(kind: str, title: str, expression: str, rolls: list[int], bonus: int, total: int,
               damage: dict | None = None) -> dict:
    """d20 판정이 아닌 굴림(roll_dice, 아이템 효과)을 패널용 dict로 만든다."""
    return {
        "kind": kind, "title": title,
        "d20": None, "bonus": bonus, "bonus_label": "", "total": total,
        "target": None, "target_label": "", "good": None, "result_text": "",
        "crit": None, "damage": damage, "rolls": rolls, "expression": expression,
    }


def extract_rolls(tool_logs: list[dict]) -> list[dict]:
    """이번 턴 tool_logs에서 주사위 굴림을 일어난 순서대로 모두 뽑는다. 실패한 Tool은 건너뛴다."""
    rolls: list[dict] = []
    for log in tool_logs:
        if log.get("type") != "tool" or not log["result"].get("success"):
            continue
        tool, r = log["tool"], log["result"]

        if tool == "attack":
            rolls.append(d20_roll(
                "attack", f"⚔️ 공격: {r['target']}", r, r["attack_stat"], "target_ac", "AC",
                good=r["hit"], result_text="명중" if r["hit"] else "빗나감",
                damage=make_damage("피해", r) if r["hit"] else None,
            ))
            counter = r.get("counterattack")
            if counter:
                # 반격은 플레이어 입장에서 색을 정함: 피하면 초록, 맞으면 빨강
                rolls.append(d20_roll(
                    "counter", f"🛡️ 몬스터 반격: {r['target']}", counter, "공격 보정", "player_ac", "내 AC",
                    good=not counter["hit"], result_text="피격" if counter["hit"] else "회피",
                    damage=make_damage("받은 피해", counter) if counter["hit"] else None,
                ))

        elif tool == "skill_check":
            rolls.append(d20_roll(
                "skill", f"🎯 능력치 판정: {r['stat']}", r, r["stat"], "dc", "DC",
                good=r["passed"], result_text="성공" if r["passed"] else "실패",
            ))

        elif tool == "move_to_room" and r.get("trap"):
            trap = r["trap"]
            rolls.append(d20_roll(
                "trap", f"🪤 함정 {trap['stat']} 판정", trap, trap["stat"], "dc", "DC",
                good=trap["passed"], result_text="회피 성공" if trap["passed"] else "실패",
                damage=None if trap["passed"] else make_damage("받은 피해", trap),
            ))

        elif tool == "roll_dice":
            rolls.append(plain_roll("dice", f"🎲 주사위: {r['expression']}", r["expression"],
                                    r["rolls"], r["modifier"], r["total"]))

        elif tool == "use_item" and "roll" in r:
            if "healed" in r:
                damage = make_damage("회복", r, dice_key="effect", rolls_key="roll",
                                     bonus_key="roll_bonus", total_key="roll_total")
                rolls.append(plain_roll("item", f"🧪 {r['item']}", r["effect"], r["roll"],
                                        r.get("roll_bonus", 0), r["roll_total"], damage))
            else:
                damage = make_damage("피해", r, dice_key="effect", rolls_key="roll", bonus_key="roll_bonus")
                rolls.append(plain_roll("item", f"🔥 {r['item']}: {r['target']}", r["effect"], r["roll"],
                                        r.get("roll_bonus", 0), r["damage"], damage))
    return rolls


# ── 표시용 문자열 ─────────────────────────────────────


def signed(number: int) -> str:
    """보정값을 ' + 3' / ' - 1' 형태로 만든다. 0이면 빈 문자열."""
    if number > 0:
        return f" + {number}"
    if number < 0:
        return f" - {-number}"
    return ""


def format_calc(roll: dict) -> str:
    """계산식 한 줄. d20 판정: '12 + 3(INT) = 15 vs AC 11', 그 외: '3 + 5 + 1 = 9'."""
    if roll["d20"] is not None:
        bonus = f"{signed(roll['bonus'])}({roll['bonus_label']})" if roll["bonus"] else ""
        return f"{roll['d20']}{bonus} = {roll['total']} vs {roll['target_label']} {roll['target']}"
    dice = " + ".join(str(n) for n in roll["rolls"])
    return f"{dice}{signed(roll['bonus'])} = {roll['total']}"


def format_damage(damage: dict) -> str:
    """피해/회복 한 줄. 예: '피해 1d8+3 → 5 + 3 = 8'."""
    dice = " + ".join(str(n) for n in damage["rolls"])
    return f"{damage['label']} {damage['dice']} → {dice}{signed(damage['bonus'])} = {damage['total']}"


def history_entry(roll: dict, turn: int) -> dict:
    """최근 기록 목록에 남길 짧은 요약."""
    if roll["d20"] is not None:
        summary = f"d20 {roll['d20']} → {roll['total']} vs {roll['target_label']} {roll['target']}"
    else:
        summary = f"{roll['expression']} → {roll['total']}"
    if roll["damage"]:
        summary += f", {roll['damage']['label']} {roll['damage']['total']}"
    return {"turn": turn, "title": roll["title"], "summary": summary,
            "result_text": roll["result_text"], "good": roll["good"], "crit": roll["crit"]}
