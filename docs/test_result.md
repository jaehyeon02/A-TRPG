# 테스트 결과

## 실행 환경

| 항목 | 값 |
|---|---|
| 실행일 | 2026-12-18 |
| OS | Windows 11 |
| Python | 3.12.10 |
| pytest | 9.2.0 |
| 실행 명령 | `python -m pytest -v` |
| LLM | 실제 Gemini 호출 없음. 가짜 LLM으로만 검증 |

> 모든 테스트는 임시 DB(`tmp_path`)를 쓰고, `tests/conftest.py`의 `block_real_llm`이 실제 LLM 호출을 막습니다.
> 주사위는 `random.seed` 또는 `monkeypatch`로 값을 고정해 결과를 재현할 수 있습니다.

## 요약

```
============================= 101 passed in 7.35s =============================
```

| 파일 | 대상 | 테스트 수 | 결과 |
|---|---|---|---|
| `tests/test_tools.py` | Tool 9종 정상/예외 동작, 자연 20/1 규칙 | 27 | ✅ 전부 통과 |
| `tests/test_agent.py` | check_state 판정, 의도 분류, LLM 오류 처리, 그래프 흐름(가짜 LLM), 직업 선택 | 36 | ✅ 전부 통과 |
| `tests/test_app.py` | 가짜 LLM 모드, Streamlit 화면 흐름(AppTest), 주사위 패널, 던전 지도 | 8 | ✅ 전부 통과 |
| `tests/test_dice.py` | 주사위 패널 함수: 명중/빗나감, 반격, 대성공/대실패, 함정·판정·아이템, 주사위 없는 턴, 화면 합계 검증 | 13 | ✅ 전부 통과 |
| `tests/test_map.py` | 던전 지도: 현재/가본/안 가본 방, 정보 숨김, 잠긴 방, 연결, DOT 출력 | 7 | ✅ 전부 통과 |
| `tests/test_verify.py` | 서술 숫자 검증 규칙, 틀린 서술 다시 쓰기·요약 대체 (가짜 LLM) | 10 | ✅ 전부 통과 |
| **합계** | | **101** | **✅ 101 passed** |

## 필수 테스트 6건

| # | 요구 사항 | 테스트 함수 | 결과 |
|---|---|---|---|
| 1 | `roll_dice("1d20+3")` 결과가 4~23 범위 | `test_tools.py::test_roll_dice_range` (seed 고정, 200회) | ✅ |
| 2 | `roll_dice("abc")` 같은 잘못된 식은 에러 dict 반환 | `test_tools.py::test_roll_dice_invalid_expression` | ✅ |
| 3 | HP가 0이 되면 check_state가 phase를 `game_over`로 변경 | `test_agent.py::test_hp_zero_sets_game_over` | ✅ |
| 4 | 인벤토리에 없는 아이템 `use_item` 시 거절 | `test_tools.py::test_use_item_not_in_inventory` | ✅ |
| 5 | 연결되지 않은 방으로 `move_to_room` 시 거절 | `test_tools.py::test_move_to_unconnected_room` | ✅ |
| 6 | 전투가 10턴에 도달하면 전투 강제 종료 | `test_agent.py::test_combat_ends_after_max_turns` | ✅ |

## 추가 테스트 (주요 항목)

### 정상 동작

| 테스트 | 확인 내용 |
|---|---|
| `test_roll_dice_multiple_dice` | `2d6-1` 주사위 합과 보정 계산 |
| `test_skill_check_pass_and_fail` | DC 경계값에서 성공/실패, 한국어 능력치(힘) 입력 |
| `test_use_healing_potion` | 물약 회복량, 소모, 최대 HP 제한 |
| `test_move_to_connected_room_by_name` | 한국어 방 이름으로 이동, 몬스터 정보 반환 |
| `test_locked_room_needs_key` | 열쇠 없으면 보스 방 거절, 있으면 통과 |
| `test_trap_triggers_once` | 함정 DEX 판정 실패 시 피해, 재방문 시 미발동 |
| `test_attack_kills_monster` | 명중, 데미지 = 주사위 + 보너스, 몬스터 처치 시 반격 없음 |
| `test_attack_miss_and_counterattack` | 빗나감 후 몬스터 반격으로 HP 감소 |
| `test_pick_up_item`, `test_look_around` | 아이템 줍기, 방 정보 조회 |
| `test_boss_defeated_is_victory` | 보스 처치 시 victory |
| `test_boss_flees_is_mission_failed` | 보스가 10턴 버티고 도주하면 game_over(미션 실패) |
| `test_graph_calls_tool_and_narrates` | 키워드 분류 → gm_agent → tool_node → check_state → narrate 전체 흐름, LLM 호출 3회, 진행 표시 순서 |
| `test_ambiguous_input_uses_llm_classifier` | 키워드가 애매할 때만 LLM으로 의도 분류 |
| `test_fake_llm_plays_through_tools` | 가짜 LLM으로 둘러보기·줍기·이동·공격·치트 거절 5턴 진행 |
| `test_play_turn_shows_logs_and_sheet` | Streamlit: 행동 입력 후 사이드바(위치·phase)와 실행 로그(Tool 이름·입력 JSON) 갱신 |
| `test_new_game_resets` | Streamlit: 새 게임 시 DB와 화면 초기화 |
| `test_correct_numbers_pass` | Tool 결과와 같은 숫자만 쓴 서술은 검증 통과 |
| `test_narration_passes_first_time` | 숫자가 맞으면 한 번에 "✅ 서술 검증 통과", LLM 3회 |

### 예외 / 방어 동작

| 테스트 | 확인 내용 |
|---|---|
| `test_skill_check_invalid_stat` | 없는 능력치 거절 |
| `test_update_hp_clamped` | HP가 0 미만, 최대치 초과로 가지 않음 |
| `test_use_item_unknown_name` | 존재하지 않는 아이템(치트) 거절 |
| `test_cannot_move_during_combat` | 전투 중 이동 거절 |
| `test_attack_without_monster` | 몬스터 없는 방에서 공격 거절 |
| `test_pick_up_blocked_by_monster` | 몬스터가 있으면 줍기 거절 |
| `test_tools_without_character` | 캐릭터가 없는 빈 DB에서도 예외 없이 에러 dict |
| `test_invalid_input_skips_tools` | 치트 입력은 Tool 없이 거절, LLM 1회 |
| `test_tool_loop_limited_per_turn` | LLM이 Tool을 계속 불러도 턴당 5회로 제한 |
| `test_unknown_tool_does_not_crash` | 없는 Tool 이름을 불러도 에러 결과만 남기고 진행 |
| `test_quota_error_no_retry` | 429는 재시도 없이 "사용량 한도 초과" |
| `test_server_busy_no_retry` | 503/504는 재시도 없이 "서버가 바쁩니다" |
| `test_other_error_retries_once` | 그 밖의 오류는 1회 재시도 |
| `test_llm_error_mid_turn_raises_and_syncs` | 턴 중간 429 발생 시 오류 전달, DB 기준으로 state 복구 |
| `test_finished_game_rejects_input` | 게임 종료 후 입력은 그래프 실행 없이 안내 |
| `test_start_requires_name` | Streamlit: 이름 없이 시작하면 경고 |
| `test_wrong_damage_detected`, `test_wrong_d20_detected`, `test_wrong_hp_detected`, `test_unknown_number_detected` | 서술의 틀린 피해·d20·HP 숫자, 기록에 없는 숫자 검출 |
| `test_wrong_narration_retried_once` | 가짜 LLM이 "9 피해"(실제 8)라고 쓰면 오류를 전달해 1회 다시 쓰고, 고친 서술만 남음 |
| `test_wrong_twice_falls_back_to_summary` | 다시 써도 틀리면 Tool 결과 요약(📋)으로 대체 |
| `test_fallback_keeps_ending_banner` | 엔딩 서술이 요약으로 대체돼도 게임 오버 배너 유지 |
| `test_attack_miss_with_counterattack`, `test_multiple_rolls_in_order` | 한 턴의 여러 굴림(함정 → 공격 → 반격)을 순서대로 추출 |
| `test_natural_20_and_1` | 자연 20 "⭐ 대성공", 자연 1 "💥 대실패" 표시 |
| `test_no_dice_this_turn` | 주사위 없는 턴·실패한 Tool은 굴림 없음 |
| `test_dice_panel_and_history` | Streamlit: 주사위 카드와 최근 기록 표시, 새 게임 시 기록 초기화 |
| `test_skill_check_natural_20_and_1`, `test_attack_natural_20_hits_any_ac`, `test_attack_natural_1_always_misses`, `test_counterattack_natural_20_always_hits`, `test_trap_natural_20_and_1` | 자연 20은 합계가 모자라도 성공·명중, 자연 1은 합계가 넘쳐도 실패·빗나감 |
| `test_displayed_sums_always_correct` | 무작위 100판의 모든 굴림에서 화면 계산식(`a + b = c`)과 피해 줄의 합계가 맞음 |
| `test_start_map_hides_unvisited_rooms`, `test_dot_output` | 안 가본 방의 몬스터·아이템은 지도 데이터와 DOT 글자 어디에도 없음 |
| `test_locked_room_and_key` | 열쇠 없으면 🔒, 있으면 🔓, 들어간 뒤엔 잠금 표시 없음 |
| `test_current_map_follows_game`, `test_sidebar_map` | 이동·처치에 따라 지도(현재 위치, 몬스터)가 바뀜 |

## 수동 확인

| 항목 | 방법 | 결과 |
|---|---|---|
| 콘솔 직업 선택, 단계별 진행 표시, 키워드 분류 | `python agent.py` | ✅ 확인 |
| 429 발생 시 안내 메시지 후 게임 유지 | `python agent.py` (무료 한도 초과 상태) | ✅ 확인 |
| Streamlit 시작 → 줍기 → 이동 → 전투(attack) → 새 게임 | `USE_FAKE_LLM=true`, `python -m streamlit run app.py` | ✅ 확인 |
| 실제 Gemini로 전체 플레이 | `USE_FAKE_LLM=false` | ⏳ 무료 사용량 회복 후 진행 예정 |
