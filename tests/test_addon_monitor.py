"""Add-on starts without the TV and answers from the monitor's cached power state."""

import asyncio
import json
import time

from fastapi.testclient import TestClient


def test_status_answers_while_tv_unreachable(addon):
    def unreachable():
        raise OSError("no route to host")

    addon.controller.create_tv = unreachable
    addon.check()

    started = time.monotonic()
    data = addon.client.get("/api/v1/status").json()
    assert time.monotonic() - started < 1
    assert data["power_state"] == "off"
    assert data["in_artmode"] is False
    assert "no route to host" in data["error"]


def test_tv_coming_back_resets_art_service(addon):
    addon.tv.power = "off"
    addon.check()
    assert addon.controller.monitor.state == "off"

    addon.tv.power = "art"
    addon.tv.current = addon.tv.add_photo("MY_F1")
    addon.check()
    assert addon.controller.monitor.state == "art"
    assert addon.tv.reset_calls == 1
    assert addon.controller.monitor.current_content_id == "MY_F1"


def test_art_commands_fail_fast_outside_art_mode(addon):
    addon.tv.power = "tv"
    addon.tv.add_photo("MY_F2")
    addon.check()

    response = addon.client.post("/api/v1/show", json={"content_id": "MY_F2"})
    assert (response.status_code, response.json()["error"]["code"]) == (409, "tv_not_in_art_mode")
    assert addon.tv.selected == []


def test_show_image_in_art_mode_updates_current_artwork(addon):
    addon.tv.add_photo("MY_F2")
    addon.check()

    data = addon.client.post("/api/v1/show", json={"content_id": "MY_F2"}).json()
    assert data["shown"] == "MY_F2"
    assert addon.tv.selected == ["MY_F2"]
    assert addon.client.get("/api/v1/status").json()["current_content_id"] == "MY_F2"


def test_missing_tv_ip_is_reported_instead_of_exiting(theframe, tmp_path):
    path = tmp_path / "options.json"
    path.write_text(json.dumps({"token_file": str(tmp_path / "token.txt")}))
    controller = theframe.TheFrameController(options_file=str(path))

    with TestClient(controller.app) as client:     # runs the lifespan; no monitor is started
        data = client.get("/api/v1/status").json()
    assert data["error"]["code"] == "not_configured"
    assert "tv_ip" in data["error"]["message"]


def test_power_on_needs_ip_control_or_mac(addon):
    data = addon.client.post("/api/v1/power_on").json()
    assert data["error"]["code"] == "wake_unavailable"
    assert "tv_mac" in data["error"]["message"]


def test_power_check_that_never_answers_counts_as_off(theframe, addon, monkeypatch):
    monkeypatch.setattr(theframe, "TV_CHECK_TIMEOUT", 0.1)
    addon.tv.latency = 10
    asyncio.run(addon.controller.monitor.check())
    assert addon.controller.monitor.state == "off"
    assert "did not answer" in addon.controller.monitor.error


def test_polls_steadily_in_standby_and_backs_off_only_while_unreachable(addon):
    monitor = addon.controller.monitor
    monitor.state = "standby"
    assert monitor.next_delay("standby", 10) == 10
    monitor.state = "art"
    assert monitor.next_delay("art", 10) == 10
    monitor.state = "off"
    assert monitor.next_delay("standby", 10) == 10        # just changed: check again soon
    assert monitor.next_delay("off", 10) == 20
    assert monitor.next_delay("off", 20) == 30            # capped at POLL_INTERVAL_MAX
    assert monitor.next_delay("off", 30) == 30


def test_status_reports_connected_event_clients(addon):
    addon.check()
    assert addon.client.get("/api/v1/status").json()["event_clients"] == 0
    addon.controller.events.queues.add(asyncio.Queue())
    assert addon.client.get("/api/v1/status").json()["event_clients"] == 1


def test_tv_events_update_the_status_at_once(addon):
    addon.check()
    tv, monitor = addon.tv, addon.controller.monitor
    events = []
    queue = asyncio.Queue()
    addon.controller.events.queues.add(queue)

    tv.push("image_selected", content_id="MY_F7", matte_id="none", is_shown="Yes")
    assert monitor.current_content_id == "MY_F7"
    tv.push("art_mode_changed", status="off")
    assert (monitor.state, monitor.current_content_id) == ("tv", None)
    tv.push("art_mode_changed", status="on")
    assert monitor.state == "art"
    tv.push("go_to_standby")
    assert monitor.state == "standby"
    tv.push("wakeup")
    assert monitor._wakeup.is_set()                         # checks again right away

    while not queue.empty():
        events.append(queue.get_nowait())
    assert [data["power_state"] for _, data in events] == ["art", "tv", "art", "standby"]


def test_art_mode_event_triggers_a_check_and_images_count_only_in_art_mode(addon):
    addon.check()
    monitor = addon.controller.monitor
    addon.tv.push("go_to_standby")
    addon.tv.push("image_selected", content_id="MY_F8", is_shown="Yes")     # sent in standby too
    assert monitor.current_content_id is None

    monitor._wakeup.clear()
    addon.tv.push("art_mode_changed", status="on")
    assert monitor._wakeup.is_set()     # the check fetches the current image and runs a queued sync


def test_checks_less_often_while_the_tv_pushes_events(addon):
    addon.check()
    monitor = addon.controller.monitor
    assert addon.client.get("/api/v1/status").json()["tv_events"] is True
    assert monitor.next_delay("art", 10) == 30
    addon.tv.connected = False
    assert monitor.next_delay("art", 10) == 10


def test_standby_on_art_api_6_is_not_shown_as_tv_mode(theframe, addon):
    """the November 2026 firmware sends no go_to_standby, only art mode off, before REST says standby"""
    addon.tv.api_version = "6.0.0.0"
    addon.check()
    monitor = addon.controller.monitor
    assert addon.client.get("/api/v1/status").json()["art_api"] == "6.0.0.0"
    assert monitor.next_delay("art", 10) == 10              # no events to rely on: keep the shorter interval
    seen = []
    set_state = monitor.set_state
    monitor.set_state = lambda state: (seen.append(state), set_state(state))

    monitor._wakeup.clear()
    addon.tv.push("art_mode_changed", status="off")
    assert monitor.state == "art" and monitor._wakeup.is_set()
    assert monitor.next_delay("art", 10) == theframe.SETTLE_INTERVAL
    addon.tv.power = "tv"                                   # what the TV reports on its way to standby
    addon.check()
    addon.tv.power = "standby"
    addon.check()
    addon.check()
    assert monitor.state == "standby"
    assert "tv" not in seen


def test_switching_to_tv_mode_on_art_api_6_is_shown_after_two_checks(addon):
    addon.tv.api_version = "6.0.0.0"
    addon.check()
    monitor = addon.controller.monitor
    addon.tv.push("art_mode_changed", status="off")
    addon.tv.power = "tv"
    addon.check()
    assert monitor.state == "art"
    addon.check()
    assert monitor.state == "tv"
    addon.tv.push("art_mode_changed", status="on")
    assert monitor.state == "art" and not monitor.settling


def test_art_api_version_is_read_again_when_the_tv_comes_back(addon):
    addon.check()
    assert addon.controller.monitor.announces_power is True
    addon.tv.power = "off"                                  # firmware update
    addon.check()
    addon.tv.api_version, addon.tv.power = "6.0.0.0", "art"
    addon.check()
    assert addon.controller.monitor.art_api == "6.0.0.0"
    assert addon.controller.monitor.announces_power is False
