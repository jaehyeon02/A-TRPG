"""테스트 공통 준비물: 임시 DB와 주사위 고정 도우미."""

import pytest

import config
import db
import tools


@pytest.fixture
def game(tmp_path, monkeypatch):
    """임시 DB에 전사 캐릭터를 만들고 그 캐릭터 정보를 돌려준다 (실제 game.db는 건드리지 않음)."""
    monkeypatch.setattr(config, "DB_PATH", tmp_path / "test.db")
    return db.create_character("테스터", "warrior")


@pytest.fixture
def fix_rolls(monkeypatch):
    """tools 안의 random.randint가 정해 둔 값을 차례로 반환하게 만드는 함수를 돌려준다."""
    def _fix(*values: int) -> None:
        queue = list(values)
        monkeypatch.setattr(tools.random, "randint", lambda a, b: queue.pop(0))
    return _fix


@pytest.fixture(autouse=True)
def block_real_llm(monkeypatch):
    """모든 테스트에서 실제 Gemini 호출을 막는다 (가짜 LLM만 사용, 무료 사용량 보호)."""
    def _blocked():
        raise RuntimeError("테스트에서는 실제 LLM을 부를 수 없습니다. 가짜 LLM을 넘기세요.")
    monkeypatch.setattr(config, "get_llm", _blocked)
