import sys
import os
import asyncio
from unittest.mock import MagicMock, patch

WORKER_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", "Local_worker", "Worker"))
if WORKER_DIR not in sys.path:
    sys.path.insert(0, WORKER_DIR)


def test_server_health_check_reports_busy_and_job_id():
    import server

    orig_lock = server.job_lock
    orig_job = server._current_job_id
    try:
        # Idle state
        res_idle = asyncio.run(server.health_check())
        assert res_idle["status"] == "ok"
        assert res_idle["busy"] is False
        assert res_idle["current_job_id"] is None

        # Busy state (lock held + _current_job_id set)
        assert server.job_lock.acquire(blocking=False)
        server._current_job_id = 31132
        res_busy = asyncio.run(server.health_check())
        assert res_busy["status"] == "ok"
        assert res_busy["busy"] is True
        assert res_busy["current_job_id"] == 31132
    finally:
        server._current_job_id = orig_job
        if server.job_lock.locked():
            server.job_lock.release()
        server.job_lock = orig_lock


def test_dispatcher_send_heartbeat_syncs_busy_from_worker():
    import dispatcher

    status_map = {
        "http://127.0.0.1:9000": {
            "status": "idle",
            "last_job": None,
        }
    }
    mock_hr = MagicMock(status_code=200)
    mock_hr.json.return_value = {"status": "ok", "busy": True, "current_job_id": 31132}

    mock_hub_resp = MagicMock(status_code=200)
    mock_hub_resp.json.return_value = {}

    with patch.object(dispatcher.requests, "get", return_value=mock_hr), \
         patch.object(dispatcher, "post_hub", return_value=(mock_hub_resp, "http://localhost:8000")) as mock_post:
        dispatcher.send_heartbeat(status_map)

    mock_post.assert_called_once()
    payload = mock_post.call_args.kwargs["json"]
    assert payload["status"] == "busy"
    assert payload["current_job_id"] == 31132
    assert status_map["http://127.0.0.1:9000"]["status"] == "busy"
    assert status_map["http://127.0.0.1:9000"]["last_job"] == 31132
