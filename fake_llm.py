"""실제 Gemini 없이 화면과 Tool 흐름을 확인하기 위한 데모용 가짜 LLM.

.env에 USE_FAKE_LLM=true를 넣으면 config.get_llm()이 이 객체를 돌려준다.
- 의도 분류: 키워드 규칙으로 흉내
- GM 판단: 플레이어 입력의 키워드와 현재 방 정보를 보고 Tool 하나를 골라 호출
- 서술: Tool 결과(JSON)를 짧은 문장으로 정리
주사위 등 모든 숫자는 진짜 Tool(Python 코드)이 만든다.
"""

import json

from langchain_core.messages import AIMessage, HumanMessage, SystemMessage, ToolMessage

import config
import db
from verify import describe_result

JOSA = ["으로", "에게", "을", "를", "이", "가", "은", "는", "로", "에", "의"]


def strip_josa(word: str) -> str:
    """단어 끝의 흔한 조사를 떼어 낸다 (예: 물약을 → 물약)."""
    for josa in JOSA:
        if word.endswith(josa) and len(word) > len(josa) + 1:
            return word[: -len(josa)]
    return word


def find_name(text: str, candidates: dict) -> str | None:
    """입력 문장에서 candidates(ID → {"name": ...}) 중 언급된 것의 이름을 찾는다."""
    words = [strip_josa(w) for w in text.split() if len(w) >= 2]
    for cid, info in candidates.items():
        if info["name"] in text or cid in text.lower():
            return info["name"]
    for info in candidates.values():
        if any(len(w) >= 2 and w in info["name"] for w in words):
            return info["name"]
    return None


def matched_intents(text: str) -> list[str]:
    """키워드 규칙에 걸린 의도 목록을 반환한다."""
    rules = db.load_json(config.INTENT_KEYWORDS_PATH)
    return [intent for intent, words in rules.items() if any(k in text.lower() for k in words)]


def choose_tool(text: str) -> tuple[str, dict]:
    """플레이어 입력과 현재 게임 상태를 보고 호출할 Tool 이름과 인자를 고른다."""
    char = db.get_character()
    room_id = char["current_room"]
    rooms = db.load_scenario()["rooms"]
    items = db.load_items()
    monster = db.get_monster(room_id)
    monster_alive = bool(monster and monster["alive"])
    intents = matched_intents(text)

    if "전투" in intents and monster_alive:
        return "attack", {"target": monster["name"]}

    if "아이템" in intents:
        picking = any(k in text for k in ["줍", "주워"])
        if picking:
            floor = {i: items[i] for i in db.get_room_items(room_id)}
            name = find_name(text, floor) or next((v["name"] for v in floor.values()), None)
            return "pick_up_item", {"item_name": name or text}
        name = find_name(text, items)
        if name:
            return "use_item", {"item_name": name}
        return "get_character", {}

    if "이동" in intents:
        connected = {r: rooms[r] for r in rooms[room_id]["connections"]}
        name = find_name(text, rooms)
        if name:
            return "move_to_room", {"room_id": name}
        if "돌아" in text:
            return "move_to_room", {"room_id": next(iter(connected))}
        return "look_around", {}

    if "조사" in intents and any(k in text for k in ["찾", "뒤지", "뒤진", "뒤져"]):
        return "skill_check", {"stat": "INT", "dc": 12}

    return "look_around", {}


def narrate_from_record(record: str) -> str:
    """narrate 단계에 들어오는 '[이번 턴 기록]' 텍스트에서 Tool 결과와 이벤트를 뽑아 서술을 만든다."""
    if "플레이어 의도: 잘못된 입력" in record:
        return "🤖 [가짜 LLM] 그런 일은 이 광산에서 일어날 수 없습니다. 주변을 살펴보거나 다른 방으로 이동해 보세요."

    sentences = []
    for line in record.splitlines():
        if line.startswith("- ") and " → " in line:
            call, result_json = line[2:].split(" → ", 1)
            try:
                sentences.append(describe_result(call.split("(", 1)[0], json.loads(result_json)))
            except (json.JSONDecodeError, KeyError):
                sentences.append(call)
        elif line.startswith("게임 이벤트: ") and "(없음)" not in line:
            sentences.append(line.removeprefix("게임 이벤트: "))

    body = " ".join(sentences) or "아무 일도 일어나지 않았다."
    return f"🤖 [가짜 LLM] {body} 다음엔 무엇을 할까?"


class FakeGameLLM:
    """LangChain 채팅 모델처럼 invoke / bind_tools를 흉내 내는 데모용 가짜 LLM."""

    def __init__(self, tools_bound: bool = False):
        self.tools_bound = tools_bound

    def bind_tools(self, tools_list) -> "FakeGameLLM":
        """Tool이 연결된 버전을 반환한다."""
        return FakeGameLLM(tools_bound=True)

    def invoke(self, messages: list) -> AIMessage:
        """어느 단계에서 불렸는지 메시지 내용으로 알아내 알맞은 가짜 응답을 만든다."""
        system = next((str(m.content) for m in messages if isinstance(m, SystemMessage)), "")
        last = messages[-1]

        # narrate / game_end
        if isinstance(last, HumanMessage) and str(last.content).startswith("[이번 턴 기록]"):
            return AIMessage(content=narrate_from_record(str(last.content)))

        # classify_intent (키워드가 애매할 때)
        if "분류기" in system:
            intents = [i for i in matched_intents(str(last.content)) if i != "잘못된 입력"]
            return AIMessage(content=intents[0] if intents else "조사")

        # gm_agent: Tool 결과를 받은 뒤에는 마무리
        if isinstance(last, ToolMessage) or not self.tools_bound:
            return AIMessage(content="(가짜 GM) Tool 결과를 확인했다.")

        # gm_agent: 플레이어 입력을 보고 Tool 하나 호출
        name, args = choose_tool(str(last.content))
        return AIMessage(content="", tool_calls=[{"name": name, "args": args, "id": f"fake_{name}"}])
