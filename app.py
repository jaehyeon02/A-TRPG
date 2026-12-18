"""Streamlit UI: 캐릭터 생성 → 채팅으로 플레이, 주사위 패널, 사이드바 캐릭터 시트, Agent 실행 로그.

실행: python -m streamlit run app.py
"""

import json

import streamlit as st
from langchain_core.messages import AIMessage, HumanMessage

import agent
import config
import db
import dice
import dungeon_map

PHASE_LABELS = {
    "exploration": "🧭 탐험",
    "combat": "⚔️ 전투",
    "game_over": "💀 게임 오버",
    "victory": "🏆 승리",
}

st.set_page_config(page_title="AI GM TRPG - 버려진 광산", page_icon="🎲", layout="wide")


@st.cache_resource
def load_llm():
    """LLM 객체를 한 번만 만들어 재사용한다."""
    return config.get_llm()


def reset_game() -> None:
    """DB와 화면 상태를 모두 초기화한다 ('새 게임' 버튼)."""
    db.init_db(reset=True)
    for key in ["game", "error", "dice_history"]:
        st.session_state.pop(key, None)


# ── 시작 화면 ─────────────────────────────────────────


def show_start_screen() -> None:
    """캐릭터 이름과 직업을 고르고 모험을 시작하는 화면."""
    scenario = db.load_scenario()
    classes = db.load_classes()

    st.title(f"🎲 AI 게임 마스터: {scenario['title']}")
    st.write(scenario["intro"])
    if config.USE_FAKE_LLM:
        st.info("🤖 가짜 LLM 모드입니다. Gemini를 호출하지 않습니다. (.env의 USE_FAKE_LLM)")

    name = st.text_input("캐릭터 이름", placeholder="예: 아린")
    class_id = st.radio(
        "직업",
        options=list(classes),
        format_func=lambda cid: f"{classes[cid]['name']}: {classes[cid]['description']}",
    )
    job = classes[class_id]
    stats = " · ".join(f"{k} {v:+d}" for k, v in job["stats"].items())
    items = db.load_items()
    start_items = ", ".join(f"{items[i]['name']} x{n}" for i, n in job["starting_items"].items())
    st.caption(f"HP {job['max_hp']} · {stats} · 시작 아이템: {start_items}")

    if st.button("모험 시작", type="primary"):
        if not name.strip():
            st.warning("캐릭터 이름을 입력하세요.")
            return
        try:
            load_llm()  # API 키 등 설정 문제를 시작할 때 바로 알려줌
        except ValueError as e:
            st.error(str(e))
            return
        st.session_state.game = agent.start_game(name, class_id)
        st.session_state.dice_history = []
        st.rerun()


# ── 게임 화면 ─────────────────────────────────────────


def show_sidebar(state: dict) -> None:
    """사이드바에 캐릭터 시트를 그린다."""
    char = db.get_character()
    rooms = db.load_scenario()["rooms"]
    items = db.load_items()

    with st.sidebar:
        st.header(f"🧝 {char['name']}")
        st.caption(char["class_name"])

        st.write(f"❤️ HP {char['hp']} / {char['max_hp']}")
        st.progress(char["hp"] / char["max_hp"])

        cols = st.columns(3)
        for col, (stat, value) in zip(cols, char["stats"].items()):
            col.metric(stat, f"{value:+d}")

        st.subheader("🎒 인벤토리")
        if char["inventory"]:
            for item_id, qty in char["inventory"].items():
                st.write(f"- {items[item_id]['name']} x{qty}")
        else:
            st.write("(비어 있음)")

        st.subheader("🗺️ 던전 지도")
        st.write(f"📍 {rooms[char['current_room']]['name']}")
        st.graphviz_chart(dungeon_map.map_to_dot(dungeon_map.current_map()), width="stretch")
        st.caption(dungeon_map.LEGEND)

        st.subheader("🎯 게임 단계")
        st.write(PHASE_LABELS.get(state["phase"], state["phase"]))
        monster = db.get_monster(char["current_room"])
        if state["phase"] == "combat" and monster and monster["alive"]:
            st.write(f"전투 턴 {state['combat_turn']} / {config.MAX_COMBAT_TURNS}")
            st.write(f"👹 {monster['name']} HP {monster['hp']} / {monster['max_hp']}")
            st.progress(monster["hp"] / monster["max_hp"])

        st.divider()
        if config.USE_FAKE_LLM:
            st.caption("🤖 가짜 LLM 모드")
        if st.button("🔄 새 게임", width="stretch"):
            reset_game()
            st.rerun()


def show_chat(state: dict) -> None:
    """대화 기록(플레이어 입력과 GM 서술)을 그린다. Tool 호출 메시지는 숨긴다."""
    for msg in state["messages"]:
        if isinstance(msg, HumanMessage):
            with st.chat_message("user"):
                st.write(msg.content)
        elif isinstance(msg, AIMessage) and not msg.tool_calls:
            with st.chat_message("assistant", avatar="🧙"):
                st.markdown(config.get_text(msg))


def show_logs(state: dict) -> None:
    """이번 턴의 의도 분류, Tool 호출(이름/입력/결과), 이벤트를 expander에 보여준다."""
    with st.expander("🎲 Agent 실행 로그 (이번 턴)", expanded=True):
        if not state["tool_logs"]:
            st.write("아직 실행 기록이 없습니다. 행동을 입력해 보세요.")
            return

        cols = st.columns(3)
        cols[0].metric("현재 단계", PHASE_LABELS.get(state["phase"], state["phase"]))
        cols[1].metric("Tool 호출", f"{sum(log['type'] == 'tool' for log in state['tool_logs'])}회")
        cols[2].metric("LLM 호출", f"{state['llm_calls']}회")

        for log in state["tool_logs"]:
            if log["type"] == "intent":
                st.markdown(f"**🔎 의도 분류:** `{log['intent']}` ({log['method']})")
            elif log["type"] == "tool":
                ok = "✅" if log["result"].get("success") else "❌"
                st.markdown(f"**{ok} Tool #{log['round']}: `{log['tool']}`**")
                left, right = st.columns(2)
                left.caption("입력값")
                left.code(json.dumps(log["args"], ensure_ascii=False, indent=2), language="json")
                right.caption("결과")
                right.code(json.dumps(log["result"], ensure_ascii=False, indent=2), language="json")

        for event in state["events"]:
            st.info(f"📢 {event}")

        # 서술 검증 결과 (서술이 만들어진 뒤에 실행되므로 마지막에 표시)
        for log in state["tool_logs"]:
            if log["type"] == "verify":
                st.markdown(f"**{agent.verify_label(log)}**")
                for problem in log["problems"]:
                    st.caption(f"❗ {problem}")


DICE_HISTORY_SIZE = 10  # 패널 아래에 보여줄 최근 주사위 기록 수


def show_roll_card(roll: dict) -> None:
    """굴림 하나를 카드로 그린다: 제목, 큰 숫자, 계산식, 성공/실패 색, 대성공/대실패, 피해."""
    with st.container(border=True):
        st.markdown(f"**{roll['title']}**")
        if roll["d20"] is not None:
            st.metric("d20", roll["d20"])
        else:
            st.metric(roll["expression"], roll["total"])
        if roll["d20"] is not None or roll["damage"] is None:
            st.markdown(f"`{dice.format_calc(roll)}`")  # 아이템은 아래 회복/피해 줄과 같아서 생략

        if roll["good"] is not None:
            color, mark = ("green", "✅") if roll["good"] else ("red", "❌")
            st.markdown(f":{color}[**{mark} {roll['result_text']}**]")
        if roll["crit"]:
            st.badge(roll["crit"], color="orange" if roll["d20"] == 20 else "red")
        if roll["damage"]:
            icon = "💚" if roll["damage"]["label"] == "회복" else "🩸"
            st.markdown(f"{icon} {dice.format_damage(roll['damage'])}")


def show_dice_panel(state: dict) -> None:
    """오른쪽 '🎲 주사위' 패널: 이번 턴 굴림 전부 + 최근 기록 10개."""
    st.subheader("🎲 주사위")
    rolls = dice.extract_rolls(state["tool_logs"])
    if not rolls:
        st.info(dice.NO_ROLL_MESSAGE)
    for roll in rolls:
        show_roll_card(roll)

    history = st.session_state.get("dice_history", [])
    st.markdown("**📜 최근 주사위 기록**")
    if not history:
        st.caption("아직 기록이 없습니다.")
    for entry in reversed(history[-DICE_HISTORY_SIZE:]):  # 최신이 위로
        if entry["good"] is None:
            result = ""
        else:
            color = "green" if entry["good"] else "red"
            result = f" · :{color}[{entry['result_text']}]"
        crit = f" {entry['crit']}" if entry["crit"] else ""
        st.caption(f"T{entry['turn']} · {entry['title']} · {entry['summary']}{result}{crit}")


def record_dice_history(state: dict) -> None:
    """이번 턴 굴림을 최근 기록에 추가한다 (턴 번호 = 지금까지 플레이어 입력 수)."""
    turn = sum(isinstance(m, HumanMessage) for m in state["messages"])
    history = st.session_state.setdefault("dice_history", [])
    history.extend(dice.history_entry(roll, turn) for roll in dice.extract_rolls(state["tool_logs"]))
    del history[:-DICE_HISTORY_SIZE]  # 오래된 기록은 버림


def handle_input(state: dict, user_input: str) -> None:
    """플레이어 입력을 Agent에 넘기고, 단계별 진행 상황을 실시간으로 보여준다."""
    with st.chat_message("user"):
        st.write(user_input)

    with st.status("🧙 GM이 상황을 판단하는 중...", expanded=True) as status:
        graph = agent.build_graph(load_llm(), progress=status.write)
        try:
            st.session_state.game = agent.run_turn(graph, state, user_input)
            record_dice_history(st.session_state.game)
            status.update(label="✅ 완료", state="complete", expanded=False)
        except agent.LLMError as e:
            st.session_state.game = agent.sync_from_db(state)
            st.session_state.error = str(e)
            status.update(label="⚠️ LLM 호출 실패", state="error")
    st.rerun()


def show_game_screen() -> None:
    """왼쪽 채팅 + 오른쪽 주사위 패널 + 사이드바 + 실행 로그로 이루어진 게임 화면."""
    state = st.session_state.game
    show_sidebar(state)

    room = db.load_scenario()["rooms"][state["current_room"]]
    st.title("🎲 버려진 광산")
    st.caption(f"{PHASE_LABELS.get(state['phase'], state['phase'])} · 📍 {room['name']}")

    # 화면이 좁으면 Streamlit이 두 열을 위아래로 쌓는다 (채팅 → 주사위 순)
    chat_col, dice_col = st.columns([3, 2], gap="large")

    with dice_col:
        show_dice_panel(state)

    finished = state["phase"] in agent.TERMINAL_PHASES
    with chat_col:
        show_chat(state)
        if "error" in st.session_state:
            st.error(f"⚠️ {st.session_state.pop('error')}")
        if finished:
            if state["phase"] == "victory":
                st.success("🏆 모험 성공! 사이드바의 '새 게임'으로 다시 도전할 수 있습니다.")
            else:
                st.error("모험이 끝났습니다. 사이드바의 '새 게임'으로 다시 도전하세요.")

    # chat_input은 열(column) 밖에서 호출해야 화면 맨 아래에 고정된다
    user_input = st.chat_input(
        "행동을 입력하세요 (예: 주변을 둘러본다, 갈림길로 간다)", disabled=finished
    )
    if user_input:
        with chat_col:
            handle_input(state, user_input)  # 처리 후 st.rerun()으로 화면 전체를 다시 그림
    show_logs(state)


# ── 시작 ──────────────────────────────────────────────

# 새로고침 등으로 DB에 캐릭터가 없는데 게임 상태만 남은 경우 시작 화면으로
if "game" in st.session_state and db.get_character() is None:
    st.session_state.pop("game")

if "game" in st.session_state:
    show_game_screen()
else:
    show_start_screen()
