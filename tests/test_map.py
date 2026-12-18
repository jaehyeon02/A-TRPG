"""던전 지도(dungeon_map.py) 테스트: 플레이어가 아는 정보만 보이는지, DOT 문자열이 맞는지."""

import db
import dungeon_map
import tools


def room(map_data: dict, room_id: str) -> dict:
    """지도 데이터에서 방 하나를 찾는다."""
    return next(r for r in map_data["rooms"] if r["id"] == room_id)


# ── build_map: 순수 함수 ──────────────────────────────

ROOMS = db.load_scenario()["rooms"]
ALL_MONSTERS = {"crossroads": "동굴 박쥐 떼", "barracks": "고블린 광부",
                "collapsed_tunnel": "해골 병사", "deep_chamber": "광산의 망령"}
ALL_ITEMS = {"entrance": ["횃불"], "barracks": ["치유 물약", "녹슨 열쇠"],
             "collapsed_tunnel": ["고급 치유 물약"]}


def test_start_map_hides_unvisited_rooms():
    """시작 시: 입구만 현재 위치, 나머지는 미탐험이고 몬스터·아이템이 숨겨진다."""
    data = dungeon_map.build_map(ROOMS, "entrance", {"entrance"}, {}, ALL_MONSTERS, ALL_ITEMS)

    assert room(data, "entrance")["status"] == "current"
    assert room(data, "entrance")["items"] == ["횃불"]
    for room_id in ["crossroads", "barracks", "collapsed_tunnel", "deep_chamber"]:
        r = room(data, room_id)
        assert r["status"] == "unvisited"
        assert r["monster"] is None and r["items"] == []  # 살아 있어도 안 보임


def test_visited_room_shows_monster():
    """가본 방은 남은 몬스터와 바닥 아이템이 보인다. 현재 위치가 아닌 가본 방은 visited."""
    data = dungeon_map.build_map(ROOMS, "barracks", {"entrance", "crossroads", "barracks"}, {},
                                 ALL_MONSTERS, ALL_ITEMS)
    assert room(data, "entrance")["status"] == "visited"
    assert room(data, "crossroads")["monster"] == "동굴 박쥐 떼"
    assert room(data, "barracks")["status"] == "current"
    assert room(data, "barracks")["items"] == ["치유 물약", "녹슨 열쇠"]
    assert room(data, "collapsed_tunnel")["monster"] is None  # 아직 안 가봄


def test_defeated_monster_not_shown():
    """몬스터를 처치하면(살아 있는 목록에서 빠지면) 표시되지 않는다."""
    alive = {k: v for k, v in ALL_MONSTERS.items() if k != "crossroads"}
    data = dungeon_map.build_map(ROOMS, "crossroads", {"entrance", "crossroads"}, {}, alive, ALL_ITEMS)
    assert room(data, "crossroads")["monster"] is None


def test_locked_room_and_key():
    """최심부는 열쇠가 없으면 잠김(🔒), 있으면 열 수 있음(🔓), 들어가 본 뒤에는 둘 다 아님."""
    visited = {"entrance", "crossroads", "collapsed_tunnel"}
    no_key = dungeon_map.build_map(ROOMS, "collapsed_tunnel", visited, {}, ALL_MONSTERS, {})
    assert room(no_key, "deep_chamber")["locked"] is True
    assert room(no_key, "barracks")["locked"] is False  # 열쇠가 필요 없는 방

    with_key = dungeon_map.build_map(ROOMS, "collapsed_tunnel", visited, {"rusty_key": 1}, ALL_MONSTERS, {})
    assert room(with_key, "deep_chamber")["locked"] is False
    assert room(with_key, "deep_chamber")["unlockable"] is True

    inside = dungeon_map.build_map(ROOMS, "deep_chamber", visited | {"deep_chamber"}, {"rusty_key": 1},
                                   ALL_MONSTERS, {})
    assert not room(inside, "deep_chamber")["locked"] and not room(inside, "deep_chamber")["unlockable"]
    assert room(inside, "deep_chamber")["monster"] == "광산의 망령"


def test_edges_are_unique():
    """연결은 방향 없이 한 번씩만: 입구-갈림길, 갈림길-숙소, 갈림길-갱도, 갱도-최심부 4개."""
    data = dungeon_map.build_map(ROOMS, "entrance", set(), {}, {}, {})
    assert data["edges"] == [
        ("entrance", "crossroads"), ("crossroads", "barracks"),
        ("crossroads", "collapsed_tunnel"), ("collapsed_tunnel", "deep_chamber"),
    ]  # 시나리오 순서대로 → Graphviz가 입구를 맨 위, 최심부를 맨 아래에 그림


# ── map_to_dot ────────────────────────────────────────

def test_dot_output():
    """DOT 문자열: 방 5개 노드, 연결 4개, 현재 위치 강조, 🔒, 안 가본 방 정보는 글자에도 없음."""
    data = dungeon_map.build_map(ROOMS, "entrance", {"entrance"}, {}, ALL_MONSTERS, ALL_ITEMS)
    dot = dungeon_map.map_to_dot(data)

    assert dot.startswith("graph dungeon {") and dot.rstrip().endswith("}")
    assert dot.count(" -- ") == 4
    for room_id in ROOMS:
        assert f"  {room_id} [label=" in dot
    entrance_line = next(line for line in dot.splitlines() if line.startswith("  entrance ["))
    assert "📍 광산 입구" in entrance_line and 'penwidth="3"' in entrance_line
    assert "🔒 광산 최심부" in dot
    assert "❔ 미탐험" in dot
    assert "  entrance -- crossroads;" in dot
    room_lines = [line for line in dot.splitlines() if line.split(" [")[0].strip() in ROOMS]
    assert len(room_lines) == 5 and all('style="rounded,' in line for line in room_lines)  # 모든 방이 둥근 상자
    for hidden in ["동굴 박쥐 떼", "고블린 광부", "광산의 망령", "녹슨 열쇠", "고급 치유 물약"]:
        assert hidden not in dot


# ── current_map: 실제 게임 상태와 연결 ─────────────────

def test_current_map_follows_game(game):
    """게임 진행(이동, 처치)에 따라 지도가 바뀐다."""
    data = dungeon_map.current_map()
    assert room(data, "entrance")["status"] == "current"
    assert room(data, "entrance")["items"] == ["횃불"]

    tools.move_to_room.invoke({"room_id": "crossroads"})
    data = dungeon_map.current_map()
    assert room(data, "crossroads")["status"] == "current"
    assert room(data, "crossroads")["monster"] == "동굴 박쥐 떼"
    assert room(data, "entrance")["status"] == "visited"

    db.set_monster_hp("crossroads", 0)
    assert room(dungeon_map.current_map(), "crossroads")["monster"] is None
