import pytest

from tests.test_door_exam import installed, reuse, prepare_board, check_stepwise_stop
from tools.starport_exam import StarportBoard


@pytest.mark.parametrize("mode", range(len(StarportBoard.modes)))
def test_starport(tmp_path, reuse, mode):
    board, ids = prepare_board(tmp_path, reuse, StarportBoard(), "starport")
    board.reset(mode)
    assert reuse.session.start(reuse.request).accepted
    end = reuse.session.wait_terminal(timeout_s=20)
    records = reuse.episodes.query(session_id=end["session_id"])["records"]
    rows = [r for r in records if r["canonical_run"]["run_id"]]
    assert board.grade(end, rows, ids), (end["reason"], board.skills, board.transitions)
    assert reuse.native_calls == [False, True] * len(rows)
    effects = [board.wiring[k] for k in board.events]
    assert len(effects) == [4, 2, 6, 5, 4, 4][mode]


@pytest.mark.parametrize("stop", ["takeover", "revoke", "budget"])
def test_starport_stop(tmp_path, reuse, stop, monkeypatch):
    board, _ = prepare_board(tmp_path, reuse, StarportBoard(), "starport")
    check_stepwise_stop(reuse, board, stop, monkeypatch, {0, 1, 3})
    assert len(board.events) == 1
