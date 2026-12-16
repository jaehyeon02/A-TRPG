"""SQLite 초기화와 CRUD, JSON 게임 데이터 로드."""

import json
import sqlite3
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator

import config

# ── JSON 데이터 로드 ──────────────────────────────────


def load_json(path: Path) -> dict:
    """JSON 파일을 읽어 dict로 반환한다."""
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def load_scenario() -> dict:
    """시나리오(방 정보) 데이터를 반환한다."""
    return load_json(config.SCENARIO_PATH)


def load_monsters() -> dict:
    """몬스터 데이터를 반환한다."""
    return load_json(config.MONSTERS_PATH)


def load_items() -> dict:
    """아이템 데이터를 반환한다."""
    return load_json(config.ITEMS_PATH)


def load_classes() -> dict:
    """직업 데이터를 반환한다."""
    return load_json(config.CLASSES_PATH)


# ── DB 연결 / 초기화 ──────────────────────────────────


@contextmanager
def get_connection() -> Iterator[sqlite3.Connection]:
    """DB 연결을 열고, with 블록이 끝나면 커밋 후 닫는다.

    테스트에서 config.DB_PATH를 바꿀 수 있도록 경로는 매번 새로 읽는다.
    """
    conn = sqlite3.connect(config.DB_PATH)
    conn.row_factory = sqlite3.Row  # 컬럼 이름으로 값을 꺼낼 수 있게
    try:
        yield conn
        conn.commit()
    finally:
        conn.close()


def init_db(reset: bool = False) -> None:
    """테이블을 만든다. reset=True면 기존 테이블을 지우고 새로 만든다."""
    with get_connection() as conn:
        if reset:
            for table in ["character", "inventory", "monster_state", "room_state", "room_items", "game_state"]:
                conn.execute(f"DROP TABLE IF EXISTS {table}")

        # 캐릭터는 한 명뿐이므로 id=1 한 줄만 사용
        conn.execute("""
            CREATE TABLE IF NOT EXISTS character (
                id INTEGER PRIMARY KEY CHECK (id = 1),
                name TEXT NOT NULL,
                class_id TEXT NOT NULL,
                hp INTEGER NOT NULL,
                max_hp INTEGER NOT NULL,
                str INTEGER NOT NULL,
                dex INTEGER NOT NULL,
                int INTEGER NOT NULL,
                current_room TEXT NOT NULL
            )""")
        conn.execute("""
            CREATE TABLE IF NOT EXISTS inventory (
                item_id TEXT PRIMARY KEY,
                quantity INTEGER NOT NULL
            )""")
        # 방마다 몬스터 최대 1마리
        conn.execute("""
            CREATE TABLE IF NOT EXISTS monster_state (
                room_id TEXT PRIMARY KEY,
                monster_id TEXT NOT NULL,
                hp INTEGER NOT NULL,
                max_hp INTEGER NOT NULL
            )""")
        conn.execute("""
            CREATE TABLE IF NOT EXISTS room_state (
                room_id TEXT PRIMARY KEY,
                visited INTEGER NOT NULL DEFAULT 0,
                trap_done INTEGER NOT NULL DEFAULT 0
            )""")
        conn.execute("""
            CREATE TABLE IF NOT EXISTS room_items (
                room_id TEXT NOT NULL,
                item_id TEXT NOT NULL,
                PRIMARY KEY (room_id, item_id)
            )""")
        conn.execute("""
            CREATE TABLE IF NOT EXISTS game_state (
                id INTEGER PRIMARY KEY CHECK (id = 1),
                phase TEXT NOT NULL,
                combat_turn INTEGER NOT NULL
            )""")


# ── 캐릭터 ────────────────────────────────────────────


def create_character(name: str, class_id: str) -> dict:
    """DB를 초기화하고 새 캐릭터와 던전 상태를 만든 뒤 캐릭터 정보를 반환한다."""
    classes = load_classes()
    if class_id not in classes:
        raise ValueError(f"알 수 없는 직업: {class_id}")
    if not name.strip():
        raise ValueError("캐릭터 이름이 비어 있습니다.")

    job = classes[class_id]
    scenario = load_scenario()
    monsters = load_monsters()

    init_db(reset=True)
    with get_connection() as conn:
        conn.execute(
            "INSERT INTO character VALUES (1, ?, ?, ?, ?, ?, ?, ?, ?)",
            (name.strip(), class_id, job["max_hp"], job["max_hp"],
             job["stats"]["STR"], job["stats"]["DEX"], job["stats"]["INT"],
             scenario["start_room"]),
        )
        for item_id, qty in job["starting_items"].items():
            conn.execute("INSERT INTO inventory VALUES (?, ?)", (item_id, qty))

        # 시나리오의 방마다 몬스터 / 방 상태 / 바닥 아이템을 채움
        for room_id, room in scenario["rooms"].items():
            conn.execute("INSERT INTO room_state (room_id) VALUES (?)", (room_id,))
            if room["monster"]:
                hp = monsters[room["monster"]]["hp"]
                conn.execute("INSERT INTO monster_state VALUES (?, ?, ?, ?)",
                             (room_id, room["monster"], hp, hp))
            for item_id in room["items"]:
                conn.execute("INSERT INTO room_items VALUES (?, ?)", (room_id, item_id))

        conn.execute("INSERT INTO game_state VALUES (1, 'exploration', 0)")
        # 시작 방은 방문한 것으로 표시
        conn.execute("UPDATE room_state SET visited = 1 WHERE room_id = ?", (scenario["start_room"],))

    return get_character()


def get_character() -> dict | None:
    """캐릭터 정보(능력치, 인벤토리 포함)를 dict로 반환한다. 없으면 None."""
    try:
        with get_connection() as conn:
            row = conn.execute("SELECT * FROM character WHERE id = 1").fetchone()
    except sqlite3.OperationalError:  # 테이블이 아직 없을 때
        return None
    if row is None:
        return None

    return {
        "name": row["name"],
        "class_id": row["class_id"],
        "class_name": load_classes()[row["class_id"]]["name"],
        "hp": row["hp"],
        "max_hp": row["max_hp"],
        "stats": {"STR": row["str"], "DEX": row["dex"], "INT": row["int"]},
        "current_room": row["current_room"],
        "inventory": get_inventory(),
    }


def set_hp(hp: int) -> None:
    """캐릭터 HP를 주어진 값으로 저장한다 (범위 검사는 호출하는 쪽에서)."""
    with get_connection() as conn:
        conn.execute("UPDATE character SET hp = ? WHERE id = 1", (hp,))


def set_current_room(room_id: str) -> None:
    """캐릭터 위치를 바꾸고 해당 방을 방문 처리한다."""
    with get_connection() as conn:
        conn.execute("UPDATE character SET current_room = ? WHERE id = 1", (room_id,))
        conn.execute("UPDATE room_state SET visited = 1 WHERE room_id = ?", (room_id,))


# ── 인벤토리 ──────────────────────────────────────────


def get_inventory() -> dict[str, int]:
    """인벤토리를 {아이템ID: 개수} 형태로 반환한다."""
    with get_connection() as conn:
        rows = conn.execute("SELECT item_id, quantity FROM inventory WHERE quantity > 0").fetchall()
    return {r["item_id"]: r["quantity"] for r in rows}


def add_item(item_id: str, quantity: int = 1) -> None:
    """인벤토리에 아이템을 추가한다."""
    with get_connection() as conn:
        conn.execute(
            """INSERT INTO inventory VALUES (?, ?)
               ON CONFLICT(item_id) DO UPDATE SET quantity = quantity + excluded.quantity""",
            (item_id, quantity),
        )


def remove_item(item_id: str, quantity: int = 1) -> bool:
    """인벤토리에서 아이템을 뺀다. 개수가 부족하면 False를 반환한다."""
    have = get_inventory().get(item_id, 0)
    if have < quantity:
        return False
    with get_connection() as conn:
        if have == quantity:
            conn.execute("DELETE FROM inventory WHERE item_id = ?", (item_id,))
        else:
            conn.execute("UPDATE inventory SET quantity = quantity - ? WHERE item_id = ?",
                         (quantity, item_id))
    return True


# ── 몬스터 ────────────────────────────────────────────


def get_monster(room_id: str) -> dict | None:
    """방에 있는 몬스터 상태(이름, HP 등)를 반환한다. 없으면 None."""
    with get_connection() as conn:
        row = conn.execute("SELECT * FROM monster_state WHERE room_id = ?", (room_id,)).fetchone()
    if row is None:
        return None
    info = load_monsters()[row["monster_id"]]
    return {
        **info,
        "monster_id": row["monster_id"],
        "room_id": room_id,
        "hp": row["hp"],
        "max_hp": row["max_hp"],
        "alive": row["hp"] > 0,
    }


def set_monster_hp(room_id: str, hp: int) -> None:
    """방에 있는 몬스터의 HP를 저장한다 (0 미만은 0으로)."""
    with get_connection() as conn:
        conn.execute("UPDATE monster_state SET hp = ? WHERE room_id = ?", (max(0, hp), room_id))


def remove_monster(room_id: str) -> None:
    """방에서 몬스터를 없앤다 (도망친 경우 등)."""
    with get_connection() as conn:
        conn.execute("DELETE FROM monster_state WHERE room_id = ?", (room_id,))


# ── 방 상태 / 바닥 아이템 ─────────────────────────────


def get_room_state(room_id: str) -> dict:
    """방의 방문 여부와 함정 처리 여부를 반환한다."""
    with get_connection() as conn:
        row = conn.execute("SELECT * FROM room_state WHERE room_id = ?", (room_id,)).fetchone()
    if row is None:
        return {"visited": False, "trap_done": False}
    return {"visited": bool(row["visited"]), "trap_done": bool(row["trap_done"])}


def mark_trap_done(room_id: str) -> None:
    """방의 함정이 이미 발동(또는 해제)되었다고 기록한다."""
    with get_connection() as conn:
        conn.execute("UPDATE room_state SET trap_done = 1 WHERE room_id = ?", (room_id,))


def get_room_items(room_id: str) -> list[str]:
    """방 바닥에 남아 있는 아이템 ID 목록을 반환한다."""
    with get_connection() as conn:
        rows = conn.execute("SELECT item_id FROM room_items WHERE room_id = ?", (room_id,)).fetchall()
    return [r["item_id"] for r in rows]


def take_room_item(room_id: str, item_id: str) -> bool:
    """방의 아이템을 주워 인벤토리로 옮긴다. 방에 없으면 False."""
    with get_connection() as conn:
        cur = conn.execute("DELETE FROM room_items WHERE room_id = ? AND item_id = ?", (room_id, item_id))
    if cur.rowcount == 0:
        return False
    add_item(item_id)
    return True


# ── 게임 진행 상태 ────────────────────────────────────


def get_game_state() -> dict:
    """현재 phase와 전투 턴 수를 반환한다."""
    with get_connection() as conn:
        row = conn.execute("SELECT phase, combat_turn FROM game_state WHERE id = 1").fetchone()
    if row is None:
        return {"phase": "exploration", "combat_turn": 0}
    return {"phase": row["phase"], "combat_turn": row["combat_turn"]}


def update_game_state(phase: str | None = None, combat_turn: int | None = None) -> None:
    """phase와 전투 턴 수 중 넘겨받은 값만 갱신한다."""
    with get_connection() as conn:
        if phase is not None:
            conn.execute("UPDATE game_state SET phase = ? WHERE id = 1", (phase,))
        if combat_turn is not None:
            conn.execute("UPDATE game_state SET combat_turn = ? WHERE id = 1", (combat_turn,))
