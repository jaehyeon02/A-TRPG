"""사이드바 던전 지도: 방과 연결 관계를 Graphviz DOT 문자열로 만든다.

- build_map(): 시나리오 + 플레이어가 아는 정보만으로 지도 데이터를 만드는 순수 함수
- map_to_dot(): 지도 데이터를 DOT 문자열로 바꾸는 순수 함수 (st.graphviz_chart가 브라우저에서 그림, 추가 설치 불필요)
- current_map(): DB에서 현재 상태를 읽어 build_map()을 부르는 도우미

안 가본 방은 이름만 보이고 몬스터·아이템은 숨긴다. 잠긴 방은 열쇠가 없으면 🔒, 있으면 🔓.
"""

import db

# 방 상태별 색 (밝은/어두운 테마 모두에서 글자가 보이도록 채움색 + 글자색을 함께 지정)
STYLES = {
    "current": {"fillcolor": "#F6C343", "fontcolor": "#1F1F1F", "color": "#B8860B", "penwidth": "3", "style": "rounded,filled,bold"},
    "visited": {"fillcolor": "#9EC5FE", "fontcolor": "#1F1F1F", "color": "#3D6FB6", "penwidth": "1.5", "style": "rounded,filled"},
    "unvisited": {"fillcolor": "#5A5A5A", "fontcolor": "#E0E0E0", "color": "#9A9A9A", "penwidth": "1", "style": "rounded,filled,dashed"},
}
LEGEND = "📍 현재 위치 · 🟦 가본 방 · ⬛ 안 가본 방 · 👹 몬스터 · 🎒 아이템 · 🔒 잠김"


def build_map(rooms: dict, current_room: str, visited: set[str], inventory: dict,
              alive_monsters: dict[str, str], floor_items: dict[str, list[str]]) -> dict:
    """플레이어가 아는 정보만 담은 지도 데이터를 만든다.

    rooms: scenario.json의 rooms
    alive_monsters: {방 ID: 살아 있는 몬스터 이름}
    floor_items: {방 ID: 바닥 아이템 이름 목록}
    반환: {"rooms": [방 정보...], "edges": [(방 ID, 방 ID), ...]}
    """
    map_rooms = []
    for room_id, room in rooms.items():
        seen = room_id in visited or room_id == current_room
        required = room["required_item"]
        map_rooms.append({
            "id": room_id,
            "name": room["name"],
            "status": "current" if room_id == current_room else ("visited" if seen else "unvisited"),
            # 열쇠가 필요한 방: 아직 못 들어가 봤고 열쇠도 없으면 잠김
            "locked": bool(required) and not seen and required not in inventory,
            "unlockable": bool(required) and not seen and required in inventory,
            # 가본 방만 몬스터·아이템 공개
            "monster": alive_monsters.get(room_id) if seen else None,
            "items": floor_items.get(room_id, []) if seen else [],
        })

    # 연결은 한 번씩만, 시나리오에 처음 나온 방향 그대로 (입구가 지도 맨 위에 오도록)
    edges, seen_pairs = [], set()
    for room_id, room in rooms.items():
        for other in room["connections"]:
            pair = frozenset((room_id, other))
            if pair not in seen_pairs:
                seen_pairs.add(pair)
                edges.append((room_id, other))
    return {"rooms": map_rooms, "edges": edges}


def room_label(room: dict) -> str:
    """노드에 쓸 글자: 첫 줄은 아이콘 + 방 이름, 둘째 줄은 아는 정보."""
    icon = {"current": "📍 ", "visited": "", "unvisited": ""}[room["status"]]
    if room["locked"]:
        icon += "🔒 "
    elif room["unlockable"]:
        icon += "🔓 "

    details = []
    if room["status"] == "unvisited":
        details.append("❔ 미탐험")
    else:
        if room["monster"]:
            details.append(f"👹 {room['monster']}")
        if room["items"]:
            details.append(f"🎒 {len(room['items'])}개")
    second_line = "\\n" + " ".join(details) if details else ""
    return f"{icon}{room['name']}{second_line}"


def map_to_dot(map_data: dict) -> str:
    """지도 데이터를 Graphviz DOT 문자열(무방향 그래프)로 바꾼다."""
    lines = [
        "graph dungeon {",
        '  graph [bgcolor="transparent", rankdir=TB, nodesep=0.3, ranksep=0.35];',
        '  node [shape=box, style="rounded,filled", fontname="sans-serif", fontsize=11, margin="0.12,0.06"];',
        '  edge [color="#9A9A9A", penwidth=2];',
    ]
    for room in map_data["rooms"]:
        style = STYLES[room["status"]]
        attrs = ", ".join(f'{key}="{value}"' for key, value in style.items())
        lines.append(f'  {room["id"]} [label="{room_label(room)}", {attrs}];')
    for a, b in map_data["edges"]:
        lines.append(f"  {a} -- {b};")
    lines.append("}")
    return "\n".join(lines)


def current_map() -> dict:
    """DB에서 현재 위치, 방문 기록, 인벤토리, 몬스터, 바닥 아이템을 읽어 지도 데이터를 만든다."""
    char = db.get_character()
    rooms = db.load_scenario()["rooms"]
    items = db.load_items()

    visited, alive, floor = set(), {}, {}
    for room_id in rooms:
        if db.get_room_state(room_id)["visited"]:
            visited.add(room_id)
        monster = db.get_monster(room_id)
        if monster and monster["alive"]:
            alive[room_id] = monster["name"]
        floor[room_id] = [items[i]["name"] for i in db.get_room_items(room_id)]

    return build_map(rooms, char["current_room"], visited, char["inventory"], alive, floor)
