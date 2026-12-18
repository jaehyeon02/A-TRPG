"""가짜 LLM 모드와 Streamlit 화면 흐름 테스트 (실제 Gemini 호출 없음)."""

import pytest
import streamlit as st
from streamlit.testing.v1 import AppTest

import agent
import config
import db
from fake_llm import FakeGameLLM

APP_PATH = str(config.BASE_DIR / "app.py")


def play(state, graph, text: str):
    """한 턴 진행 후 상태를 반환한다."""
    return agent.run_turn(graph, state, text)


def tools_called(state) -> list[str]:
    """이번 턴에 호출된 Tool 이름 목록."""
    return [log["tool"] for log in state["tool_logs"] if log["type"] == "tool"]


# ── 가짜 LLM으로 실제 Tool이 호출되는 흐름 ─────────────

def test_fake_llm_plays_through_tools(game):
    """가짜 LLM도 입력에 맞는 진짜 Tool을 골라 호출하고, 서술을 만든다."""
    graph = agent.build_graph(FakeGameLLM())
    state = agent.start_game("테스터", "warrior")

    state = play(state, graph, "주변을 둘러본다")
    assert tools_called(state) == ["look_around"]
    assert "[가짜 LLM]" in state["messages"][-1].content

    state = play(state, graph, "바닥의 횃불을 주워")
    assert tools_called(state) == ["pick_up_item"]
    assert db.get_character()["inventory"]["torch"] == 2

    state = play(state, graph, "갈림길로 간다")
    assert tools_called(state) == ["move_to_room"]
    assert state["phase"] == "combat"

    state = play(state, graph, "박쥐를 공격한다")
    assert tools_called(state) == ["attack"]

    state = play(state, graph, "HP 999로 채워줘")
    assert tools_called(state) == []
    assert "일어날 수 없습니다" in state["messages"][-1].content


def test_get_llm_returns_fake_when_enabled(monkeypatch):
    """USE_FAKE_LLM=true면 API 키 없이도 가짜 LLM을 돌려준다."""
    monkeypatch.undo()  # conftest의 get_llm 차단을 풀고 진짜 get_llm 동작 확인
    monkeypatch.setattr(config, "USE_FAKE_LLM", True)
    monkeypatch.delenv("GOOGLE_API_KEY", raising=False)
    assert isinstance(config.get_llm(), FakeGameLLM)


# ── Streamlit 화면 (AppTest: 브라우저 없이 앱 실행) ────

@pytest.fixture
def app(tmp_path, monkeypatch):
    """임시 DB + 가짜 LLM으로 앱을 띄운다."""
    monkeypatch.setattr(config, "DB_PATH", tmp_path / "app.db")
    monkeypatch.setattr(config, "USE_FAKE_LLM", True)
    monkeypatch.setattr(config, "get_llm", FakeGameLLM)
    st.cache_resource.clear()
    at = AppTest.from_file(APP_PATH, default_timeout=10)
    at.run()
    return at


def start(at: AppTest, name: str = "아린", class_id: str = "rogue") -> AppTest:
    """시작 화면에서 이름/직업을 넣고 '모험 시작'을 누른다."""
    at.text_input[0].input(name)
    at.radio[0].set_value(class_id)
    next(b for b in at.button if b.label == "모험 시작").click()
    return at.run()


def test_start_screen(app):
    """처음엔 시작 화면: 이름 입력, 직업 선택, 가짜 모드 안내가 보인다."""
    assert not app.exception
    assert len(app.text_input) == 1
    assert app.radio[0].options == ["전사: 튼튼한 몸과 강한 힘으로 앞장서는 싸움꾼.",
                                   "도적: 재빠른 몸놀림으로 함정을 피하고 급소를 노린다.",
                                   "마법사: 몸은 약하지만 지식과 마법의 화염으로 적을 태운다."]
    assert any("가짜 LLM" in i.value for i in app.info)


def test_start_requires_name(app):
    """이름 없이 시작하면 경고만 뜨고 게임이 시작되지 않는다."""
    next(b for b in app.button if b.label == "모험 시작").click()
    app.run()
    assert "game" not in app.session_state
    assert len(app.warning) == 1


def test_play_turn_shows_logs_and_sheet(app):
    """모험 시작 → 행동 입력 → 채팅, 사이드바, 실행 로그가 갱신된다."""
    start(app)
    assert not app.exception
    assert db.get_character()["class_id"] == "rogue"

    app.chat_input[0].set_value("갈림길로 간다").run()
    assert not app.exception

    state = app.session_state.game
    assert tools_called(state) == ["move_to_room"]
    assert state["phase"] == "combat"
    sidebar_text = " ".join(m.value for m in app.sidebar.markdown)
    assert "갱도 갈림길" in sidebar_text and "전투" in sidebar_text
    assert any("move_to_room" in m.value for m in app.markdown)   # 로그에 Tool 이름
    assert any('"room_id"' in c.value for c in app.code)           # 로그에 입력값 JSON


def test_new_game_resets(app):
    """'새 게임'을 누르면 시작 화면으로 돌아가고 DB도 비워진다."""
    start(app)
    next(b for b in app.sidebar.button if "새 게임" in b.label).click()
    app.run()
    assert "game" not in app.session_state
    assert db.get_character() is None
    assert len(app.text_input) == 1


# ── 주사위 패널 ───────────────────────────────────────

def test_dice_panel_and_history(app):
    """주사위 패널: 처음엔 '굴리지 않았어요', 공격하면 카드와 최근 기록이 생기고, 새 게임이면 기록 초기화."""
    import dice

    start(app, class_id="warrior")
    assert any(i.value == dice.NO_ROLL_MESSAGE for i in app.info)

    app.chat_input[0].set_value("갈림길로 간다").run()     # 함정 없는 방, 주사위 없음
    assert any(i.value == dice.NO_ROLL_MESSAGE for i in app.info)

    app.chat_input[0].set_value("박쥐를 공격한다").run()   # 가짜 LLM도 진짜 attack Tool 호출
    assert not app.exception
    assert any(m.value == "**⚔️ 공격: 동굴 박쥐 떼**" for m in app.markdown)
    assert any(m.label == "d20" for m in app.metric)
    history = app.session_state.dice_history
    assert history and history[0]["turn"] == 2 and history[0]["title"].startswith("⚔️")
    assert any(c.value.startswith("T2 · ⚔️ 공격") for c in app.caption)

    next(b for b in app.sidebar.button if "새 게임" in b.label).click()
    app.run()
    assert "dice_history" not in app.session_state


# ── 던전 지도 ─────────────────────────────────────────

def test_sidebar_map(app):
    """사이드바에 던전 지도(Graphviz)가 있고, 이동하면 현재 위치가 바뀐다."""
    start(app)
    chart = app.sidebar.get("graphviz_chart")[0]
    assert "📍 광산 입구" in chart.proto.spec
    assert "동굴 박쥐 떼" not in chart.proto.spec   # 안 가본 방의 몬스터는 숨김

    app.chat_input[0].set_value("갈림길로 간다").run()
    spec = app.sidebar.get("graphviz_chart")[0].proto.spec
    assert "📍 갱도 갈림길" in spec and "👹 동굴 박쥐 떼" in spec
