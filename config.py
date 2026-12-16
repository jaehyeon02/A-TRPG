"""프로젝트 설정: .env 로드, 경로, 게임 상수, LLM 생성."""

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
SYSTEM_PROMPT_PATH = PROMPT_DIR / "system_prompt.txt"
DB_PATH = BASE_DIR / "game.db"

# ── 게임 규칙 상수 ─────────────────────────────────────
MAX_COMBAT_TURNS = 10        # 전투 최대 턴 수 (넘기면 적이 도망)
MAX_TOOL_CALLS_PER_TURN = 5  # 한 턴에 gm_agent ↔ tool_node 반복 최대 횟수

# ── LLM 설정 ──────────────────────────────────────────
LLM_PROVIDER = os.getenv("LLM_PROVIDER", "openai").strip().lower()
LLM_TEMPERATURE = float(os.getenv("LLM_TEMPERATURE", "0.7"))

# 제공자별 기본 모델 (LLM_MODEL이 비어 있을 때 사용)
DEFAULT_MODELS = {
    "openai": "gpt-4o-mini",
    "gemini": "gemini-2.0-flash",
    "claude": "claude-sonnet-5-5",
}

# 제공자별 API 키 환경 변수 이름
API_KEY_NAMES = {
    "openai": "OPENAI_API_KEY",
    "gemini": "GOOGLE_API_KEY",
    "claude": "ANTHROPIC_API_KEY",
}

LLM_MODEL = os.getenv("LLM_MODEL", "").strip() or DEFAULT_MODELS.get(LLM_PROVIDER, "")


def check_api_key() -> None:
    """선택한 제공자의 API 키가 설정되어 있는지 확인하고, 없으면 에러를 낸다."""
    if LLM_PROVIDER not in API_KEY_NAMES:
        raise ValueError(
            f"지원하지 않는 LLM_PROVIDER: '{LLM_PROVIDER}' (openai / gemini / claude 중 선택)"
        )
    key_name = API_KEY_NAMES[LLM_PROVIDER]
    if not os.getenv(key_name):
        raise ValueError(f".env에 {key_name} 값이 없습니다. .env.example을 참고하세요.")


def get_llm():
    """설정된 제공자에 맞는 LangChain 채팅 모델 객체를 만들어 반환한다."""
    check_api_key()

    # 사용하는 제공자의 패키지만 불러오도록 함수 안에서 import
    if LLM_PROVIDER == "openai":
        from langchain_openai import ChatOpenAI
        return ChatOpenAI(model=LLM_MODEL, temperature=LLM_TEMPERATURE)

    if LLM_PROVIDER == "gemini":
        from langchain_google_genai import ChatGoogleGenerativeAI
        return ChatGoogleGenerativeAI(model=LLM_MODEL, temperature=LLM_TEMPERATURE)

    from langchain_anthropic import ChatAnthropic
    return ChatAnthropic(model=LLM_MODEL, temperature=LLM_TEMPERATURE)
