"""프로젝트 설정: .env 로드, 경로, 게임 상수, LLM(Gemini) 생성."""

import os
from pathlib import Path

from dotenv import load_dotenv

# .env 파일을 읽어 환경 변수로 등록 (없으면 조용히 넘어감)
load_dotenv()

# ── 경로 ──────────────────────────────────────────────
BASE_DIR = Path(__file__).resolve().parent
DATA_DIR = BASE_DIR / "data"
PROMPT_DIR = BASE_DIR / "prompts"

SCENARIO_PATH = DATA_DIR / "scenario.json"
MONSTERS_PATH = DATA_DIR / "monsters.json"
ITEMS_PATH = DATA_DIR / "items.json"
CLASSES_PATH = DATA_DIR / "classes.json"
SYSTEM_PROMPT_PATH = PROMPT_DIR / "system_prompt.txt"      # gm_agent용
CLASSIFY_PROMPT_PATH = PROMPT_DIR / "classify_prompt.txt"  # classify_intent용
NARRATE_PROMPT_PATH = PROMPT_DIR / "narrate_prompt.txt"    # narrate용
INTENT_KEYWORDS_PATH = DATA_DIR / "intent_keywords.json"  # 의도 분류 키워드 규칙
DB_PATH = BASE_DIR / "game.db"

# ── 게임 규칙 상수 ─────────────────────────────────────
MAX_COMBAT_TURNS = 10        # 전투 최대 턴 수 (넘기면 적이 도망)
MAX_TOOL_CALLS_PER_TURN = 5  # 한 턴에 gm_agent ↔ tool_node 반복 최대 횟수
MAX_NARRATION_RETRIES = 1    # 서술 숫자가 틀렸을 때 다시 쓰는 최대 횟수 (그래도 틀리면 요약으로 대체)
PLAYER_BASE_AC = 10          # 플레이어 방어도 = 10 + DEX 보정 (몬스터 반격 명중 기준)
MAX_DICE_COUNT = 100         # 주사위 식에서 허용하는 최대 개수 (예: 100d6)
MAX_DICE_SIDES = 1000        # 주사위 면 수 최대값
MAX_DC = 30                  # 판정 난이도 최대값

# ── LLM 설정 (Gemini) ─────────────────────────────────
DEFAULT_MODEL = "gemini-3.8-flash"
LLM_MODEL = os.getenv("LLM_MODEL", "").strip() or DEFAULT_MODEL
LLM_TIMEOUT = int(os.getenv("LLM_TIMEOUT", "30"))          # 호출 1회 최대 대기 시간(초)
LLM_MAX_RETRIES = int(os.getenv("LLM_MAX_RETRIES", "1"))   # 네트워크 오류 등 재시도 횟수 (429/503/504는 재시도 안 함)
# Gemini 3 계열은 temperature를 무시하므로 설정하지 않음

# true면 Gemini 대신 fake_llm.py의 가짜 LLM 사용 (API 키·사용량 없이 화면 확인용)
USE_FAKE_LLM = os.getenv("USE_FAKE_LLM", "false").strip().lower() in ("true", "1", "yes")


def get_llm():
    """GOOGLE_API_KEY를 확인하고 Gemini 채팅 모델 객체를 만들어 반환한다 (가짜 모드면 가짜 LLM)."""
    if USE_FAKE_LLM:
        from fake_llm import FakeGameLLM
        return FakeGameLLM()

    if not os.getenv("GOOGLE_API_KEY"):
        raise ValueError(".env에 GOOGLE_API_KEY 값이 없습니다. .env.example을 참고하세요.")

    from langchain_google_genai import ChatGoogleGenerativeAI
    # 재시도는 agent.call_llm()이 오류 종류를 보고 직접 하므로 라이브러리 자동 재시도는 끈다
    return ChatGoogleGenerativeAI(model=LLM_MODEL, timeout=LLM_TIMEOUT, max_retries=0)


def get_text(message) -> str:
    """LLM 응답 메시지에서 텍스트 부분만 꺼낸다 (Gemini signature 등 부가 데이터 제외)."""
    text = getattr(message, "text", "")
    if isinstance(text, str):
        return str(text).strip()
    # 예전 버전에서는 .text가 메서드라 호출해야 함
    if callable(text):
        return str(text()).strip()

    # 그래도 안 되면 content 블록 중 type == "text"인 것만 이어 붙임
    content = getattr(message, "content", "")
    if isinstance(content, str):
        return content.strip()
    parts = [b.get("text", "") for b in content if isinstance(b, dict) and b.get("type") == "text"]
    return "".join(parts).strip()
