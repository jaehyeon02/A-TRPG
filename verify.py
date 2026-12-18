"""서술 검증: GM 서술에 적힌 숫자가 이번 턴 Tool 결과와 맞는지 Python 코드로 확인한다.

검사 두 가지
1. 모르는 숫자: 서술 속 숫자가 이번 턴 기록(Tool 입력/결과, 이벤트, 플레이어 입력, 현재 상태) 어디에도 없으면 오류
2. 항목 불일치: "피해/데미지", "HP", "d20" 바로 옆 숫자는 그 항목의 실제 값 중 하나여야 함
   (예: 실제 피해가 8인데 "9 피해" → 오류, d20이 15인데 "d20: 12" → 오류)

검증에 계속 실패하면 describe_result()로 만든 Tool 결과 요약 문장으로 서술을 대체한다.
"""

import json
import re

ALWAYS_OK = {1, 20}  # "1d20"처럼 규칙 설명에 늘 나오는 숫자

# 항목별 패턴과, 그 항목의 값으로 인정할 결과 키 조건
DAMAGE_PATTERNS = [r"(\d+)\s*(?:의\s*)?(?:피해|데미지)", r"(?:피해|데미지)\s*[:：]?\s*(\d+)"]
HP_PATTERNS = [r"HP\s*[:：]?\s*(\d+)"]
D20_PATTERNS = [r"d20\s*[:：]\s*(\d+)", r"d20\s+(\d+)"]


def numbers_in_text(text: str) -> list[int]:
    """문자열에 들어 있는 정수를 모두 꺼낸다."""
    return [int(n) for n in re.findall(r"\d+", text)]


def collect_numbers(data, key_match=None, parent_ok: bool = False) -> set[int]:
    """dict/list 안의 숫자를 모은다. key_match를 주면 그 조건에 맞는 키 아래의 숫자만 모은다."""
    found: set[int] = set()
    if isinstance(data, dict):
        for key, value in data.items():
            ok = parent_ok or (key_match is not None and key_match(key))
            found |= collect_numbers(value, key_match, ok)
    elif isinstance(data, list):
        for value in data:
            found |= collect_numbers(value, key_match, parent_ok)
    elif isinstance(data, bool):
        pass  # True/False는 숫자로 치지 않음
    elif isinstance(data, (int, float)):
        if key_match is None or parent_ok:
            found.add(int(data))
    elif isinstance(data, str):
        if key_match is None or parent_ok:
            found |= set(numbers_in_text(data))
    return found


def find_problems(text: str, tool_logs: list[dict], context_numbers: set[int],
                  context_texts: list[str]) -> list[str]:
    """서술 text에서 숫자 오류를 찾아 설명 목록으로 반환한다. 오류가 없으면 빈 리스트.

    context_numbers: 현재 HP, 최대 HP, 전투 턴 등 서술에 나와도 되는 숫자
    context_texts: 플레이어 입력, 게임 이벤트 등 (안의 숫자도 허용)
    """
    records = [{"args": log["args"], "result": log["result"]}
               for log in tool_logs if log["type"] == "tool"]

    allowed = collect_numbers(records) | context_numbers | ALWAYS_OK
    for extra in context_texts:
        allowed |= set(numbers_in_text(extra))

    checks = [
        ("피해", DAMAGE_PATTERNS, collect_numbers(records, lambda k: "damage" in k)),
        ("HP", HP_PATTERNS, collect_numbers(records, lambda k: "hp" in k or k == "healed") | context_numbers),
        ("d20", D20_PATTERNS, collect_numbers(records, lambda k: k == "d20")),
    ]

    problems: list[str] = []
    for label, patterns, values in checks:
        for pattern in patterns:
            for match in re.finditer(pattern, text):
                number = int(match.group(1))
                if number not in values:
                    expected = sorted(values) if values else "없음"
                    problems.append(f"'{match.group(0)}': 이번 턴 {label} 값은 {expected} 중 하나여야 합니다.")

    for number in numbers_in_text(text):
        if number not in allowed:
            problems.append(f"'{number}': 이번 턴 기록에 없는 숫자입니다.")

    return list(dict.fromkeys(problems))  # 순서 유지하며 중복 제거


def fallback_text(tool_logs: list[dict], events: list[str], invalid: bool) -> str:
    """검증에 계속 실패했을 때 쓸, Tool 결과만으로 만든 요약 서술."""
    sentences = [describe_result(log["tool"], log["result"])
                 for log in tool_logs if log["type"] == "tool"]
    sentences += events
    if not sentences:
        sentences = ["그 행동은 이 광산에서 할 수 없습니다."] if invalid else ["아무 일도 일어나지 않았다."]
    return "📋 " + " ".join(sentences)


def describe_result(tool: str, result: dict) -> str:
    """Tool 결과 dict 하나를 짧은 한국어 문장으로 바꾼다."""
    if not result.get("success"):
        return f"하지만 뜻대로 되지 않았다. ({result.get('error', '실패')})"
    if tool == "attack":
        text = (f"{result['target']}을(를) 공격했다 (d20: {result['d20']}{result['bonus']:+d}="
                f"{result['total']} vs AC {result['target_ac']}, {'명중' if result['hit'] else '빗나감'}).")
        if result["hit"]:
            text += (f" {result['damage']} 피해 (주사위 {'+'.join(map(str, result['damage_roll']))}"
                     f" + 보너스 {result['damage_bonus']} = {result['damage']})!"
                     f" 남은 HP {result['monster_hp']}/{result['monster_max_hp']}.")
        counter = result.get("counterattack")
        if counter:
            if counter["hit"]:
                text += f" 반격에 {counter['damage']} 피해를 입었다 (HP {counter['hp_after']})."
            else:
                text += " 반격은 아슬아슬하게 피했다."
        return text
    if tool == "move_to_room":
        text = f"{result['room_name']}(으)로 이동했다. {result['description']}"
        trap = result.get("trap")
        if trap:
            text += f" {trap['description']} (DEX 판정 {trap['total']} vs {trap['dc']}, "
            text += "회피 성공)" if trap["passed"] else f"실패, {trap['damage']} 피해)"
        if result.get("monster"):
            text += f" {result['monster']['name']}이(가) 앞을 가로막는다!"
        return text
    if tool == "look_around":
        exits = ", ".join(result["connected_rooms"].values())
        text = f"{result['room_name']}을(를) 둘러본다. {result['description']} 갈 수 있는 곳: {exits}."
        if result["items_here"]:
            text += f" 바닥에 {', '.join(result['items_here'])}이(가) 보인다."
        return text
    if tool == "pick_up_item":
        return f"{result['item']}을(를) 주웠다."
    if tool == "use_item":
        if "healed" in result:
            return f"{result['item']}을(를) 사용해 HP를 {result['healed']} 회복했다 (HP {result['hp_after']})."
        if "damage" in result:
            return f"{result['item']}이(가) {result['target']}에게 {result['damage']} 피해를 줬다."
        if "moved_to" in result:
            return f"{result['item']}을(를) 터뜨리고 {result['moved_to']}(으)로 도망쳤다."
        return f"{result['item']}을(를) 사용했다."
    if tool == "skill_check":
        verdict = "성공" if result["passed"] else "실패"
        return f"{result['stat']} 판정 (d20: {result['d20']}{result['bonus']:+d}={result['total']} vs DC {result['dc']}, {verdict})."
    if tool == "get_character":
        return f"소지품을 확인했다: {', '.join(f'{k} x{v}' for k, v in result['inventory'].items())}."
    return json.dumps(result, ensure_ascii=False)
