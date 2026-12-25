"""Entities mirror the add-on's state and change it only through /api/v1."""

import asyncio
import logging
from unittest.mock import patch

from conftest import BASE, STATUS
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import issue_registry as ir
import pytest


def calls(addon, method, path):
    """JSON bodies of the mocked requests to one endpoint"""
    return [data for m, url, data, _ in addon.mock_calls if m == method and str(url) == BASE + path]


async def test_entities_show_the_addon_state(hass, setup_entry):
    assert hass.states.get("switch.the_frame_slideshow").state == "on"
    assert hass.states.get("number.the_frame_slideshow_interval").state == "7.0"
    assert hass.states.get("switch.the_frame_art_sea").state == "on"
    assert hass.states.get("switch.the_frame_art_forest").state == "off"
    assert hass.states.get("sensor.the_frame_sync").state == "queued"
    assert hass.states.get("binary_sensor.the_frame_in_art_mode").state == "on"


async def test_current_image_sensor_shows_the_image_metadata(hass, setup_entry):
    attributes = hass.states.get("sensor.the_frame_current_image").attributes

    assert attributes["file_name"] == "a.jpg"
    assert attributes["title"] == "Chilehaus"
    assert attributes["taken"] == "2026-08-15T12:16:09+02:00"
    assert attributes["place"] == "Hamburg, Deutschland"
    assert (attributes["latitude"], attributes["longitude"]) == (53.5482, 10.003403)
    assert "description" not in attributes      # fields the image does not have are left out


async def test_switches_and_number_set_the_addon_slideshow(hass, setup_entry, addon):
    addon.put(f"{BASE}/api/v1/slideshow", json=dict(STATUS["slideshow"], enabled=False))

    await hass.services.async_call("switch", "turn_off", {"entity_id": "switch.the_frame_slideshow"}, blocking=True)
    await hass.services.async_call("switch", "turn_on", {"entity_id": "switch.the_frame_art_forest"}, blocking=True)
    await hass.services.async_call("number", "set_value",
                                   {"entity_id": "number.the_frame_slideshow_interval", "value": 5}, blocking=True)

    assert calls(addon, "PUT", "/api/v1/slideshow") == [
        {"enabled": False},
        {"mode": "keywords", "keywords": ["Forest", "Sea"]},
        {"interval_minutes": 5},
    ]
    # the add-on's answer is mirrored without waiting for the next poll
    assert hass.states.get("switch.the_frame_slideshow").state == "off"


async def test_play_files_sets_a_playlist_and_shows_the_first_image(hass, setup_entry, addon):
    addon.put(f"{BASE}/api/v1/slideshow", json=dict(STATUS["slideshow"], mode="files", files=["b.jpg", "a.jpg"]))
    addon.post(f"{BASE}/api/v1/slideshow/next", json={"shown": "MY_F2", "position": 0, "file_name": "b.jpg"})

    await hass.services.async_call("theframe", "play_files", {"file_names": ["b.jpg", "a.jpg"]}, blocking=True)

    assert calls(addon, "PUT", "/api/v1/slideshow") == [{"mode": "files", "files": ["b.jpg", "a.jpg"], "position": -1}]
    assert len(calls(addon, "POST", "/api/v1/slideshow/next")) == 1
    # keyword switches are off while a playlist plays
    assert hass.states.get("switch.the_frame_art_sea").state == "off"


async def test_sync_conflict_is_not_an_error(hass, setup_entry, addon, caplog):
    addon.post(f"{BASE}/api/v1/sync", status=409,
               json={"error": {"code": "job_conflict", "message": "a sync is already queued"}, "job": STATUS["job"]})
    with caplog.at_level(logging.INFO):
        await hass.services.async_call("button", "press", {"entity_id": "button.the_frame_sync_files"}, blocking=True)
    assert "already queued or running" in caplog.text
    assert not [r for r in caplog.records if r.levelno >= logging.ERROR]


async def test_status_events_update_entities(hass, addon):
    from pytest_homeassistant_custom_component.common import MockConfigEntry

    pushed = dict(STATUS, current_content_id="MY_F2", current_file="b.jpg",
                  job=dict(STATUS["job"], state="running", total=2, done=1))

    async def events(self):
        yield "status", pushed
        await asyncio.Event().wait()        # stream stays open

    with patch("custom_components.theframe.api.TheFrameApi.events", events):
        entry = MockConfigEntry(domain="theframe", data={"base_url": BASE})
        entry.add_to_hass(hass)
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
        for _ in range(10):
            await asyncio.sleep(0)

        assert hass.states.get("sensor.the_frame_current_image").state == "MY_F2"
        sync = hass.states.get("sensor.the_frame_sync")
        assert (sync.state, sync.attributes["done"], sync.attributes["total"]) == ("running", 1, 2)
        assert await hass.config_entries.async_unload(entry.entry_id)


async def test_new_image_bumps_the_image_entity_so_dashboards_reload_it(hass, addon):
    from pytest_homeassistant_custom_component.common import MockConfigEntry

    next_image = asyncio.Event()

    async def events(self):
        yield "status", STATUS
        await next_image.wait()
        yield "status", dict(STATUS, current_content_id="MY_F2", current_file="b.jpg")
        await asyncio.Event().wait()

    with patch("custom_components.theframe.api.TheFrameApi.events", events):
        entry = MockConfigEntry(domain="theframe", data={"base_url": BASE})
        entry.add_to_hass(hass)
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
        for _ in range(10):
            await asyncio.sleep(0)
        before = hass.states.get("image.the_frame_current_image").state

        await asyncio.sleep(0.01)       # image_last_updated has a timestamp resolution
        next_image.set()
        for _ in range(10):
            await asyncio.sleep(0)
        after = hass.states.get("image.the_frame_current_image")
        assert after.state != before
        assert after.attributes["file_name"] == "b.jpg"
        assert await hass.config_entries.async_unload(entry.entry_id)


async def test_interval_select_for_apple_home(hass, setup_entry, addon):
    # interval 7 is not one of the choices
    assert hass.states.get("select.the_frame_slideshow_interval").state == "unknown"
    assert "10 min" in hass.states.get("select.the_frame_slideshow_interval").attributes["options"]

    addon.put(f"{BASE}/api/v1/slideshow", json=dict(STATUS["slideshow"], interval_minutes=10))
    await hass.services.async_call("select", "select_option",
                                   {"entity_id": "select.the_frame_slideshow_interval", "option": "10 min"}, blocking=True)
    assert calls(addon, "PUT", "/api/v1/slideshow") == [{"interval_minutes": 10}]
    assert hass.states.get("select.the_frame_slideshow_interval").state == "10 min"
    assert hass.states.get("number.the_frame_slideshow_interval").state == "10.0"


async def test_collection_select_loads_a_collection(hass, setup_entry, addon):
    state = hass.states.get("select.the_frame_collection")
    assert state.attributes["options"] == ["Ameland", "Sea and Sky"]
    assert state.state == "unknown"             # slideshow set by hand, no collection active

    addon.put(f"{BASE}/api/v1/slideshow", json=dict(STATUS["slideshow"], collection="Ameland", mode="files",
                                                    keywords=[], files=["b.jpg", "a.jpg"]))
    await hass.services.async_call("select", "select_option",
                                   {"entity_id": "select.the_frame_collection", "option": "Ameland"}, blocking=True)
    assert calls(addon, "PUT", "/api/v1/slideshow") == [{"collection": "Ameland"}]
    assert hass.states.get("select.the_frame_collection").state == "Ameland"
    assert hass.states.get("switch.the_frame_art_sea").state == "off"      # a playlist collection


async def test_save_and_delete_collection_actions(hass, setup_entry, addon):
    addon.put(f"{BASE}/api/v1/collections/Sea%20and%20Sky",
              json={"name": "Sea and Sky", "mode": "keywords", "keywords": ["Sea", "Sky"], "count": 2})
    addon.delete(f"{BASE}/api/v1/collections/Sea%20and%20Sky", json={"deleted": "Sea and Sky"})

    await hass.services.async_call("theframe", "save_collection",
                                   {"name": " Sea and Sky ", "keywords": ["Sea", "Sky"]}, blocking=True)
    await hass.services.async_call("theframe", "save_collection", {"name": "Sea and Sky"}, blocking=True)
    await hass.services.async_call("theframe", "delete_collection", {"name": "Sea and Sky"}, blocking=True)

    assert calls(addon, "PUT", "/api/v1/collections/Sea%20and%20Sky") == [{"keywords": ["Sea", "Sky"]}, {}]
    assert len(calls(addon, "DELETE", "/api/v1/collections/Sea%20and%20Sky")) == 1


async def test_collection_select_is_unavailable_without_collections(hass, aioclient_mock):
    from pytest_homeassistant_custom_component.common import MockConfigEntry

    aioclient_mock.get(f"{BASE}/api/v1/status", json=dict(STATUS, collections=[]))
    aioclient_mock.get(f"{BASE}/api/v1/keywords", json={"keywords": []})
    aioclient_mock.get(f"{BASE}/api/v1/files", json={"files": []})
    aioclient_mock.get(f"{BASE}/api/v1/events", text="")
    aioclient_mock.put(f"{BASE}/api/v1/editor/settings", json={"hidden_keywords": []})
    entry = MockConfigEntry(domain="theframe", data={"base_url": BASE})
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert hass.states.get("select.the_frame_collection").state == "unavailable"


async def test_ignored_keywords_are_sent_to_the_editor(hass, addon):
    """the collections editor runs in the add-on and hides the keywords ignored here, too"""
    from pytest_homeassistant_custom_component.common import MockConfigEntry

    entry = MockConfigEntry(domain="theframe", data={"base_url": BASE},
                            options={"ignore_keywords": ["TheFrame", "exportiert"]})
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert calls(addon, "PUT", "/api/v1/editor/settings") == [{"hidden_keywords": ["TheFrame", "exportiert"]}]
    assert await hass.config_entries.async_unload(entry.entry_id)


async def test_an_addon_without_settings_still_sets_up(hass, aioclient_mock):
    from pytest_homeassistant_custom_component.common import MockConfigEntry

    aioclient_mock.get(f"{BASE}/api/v1/status", json=STATUS)
    aioclient_mock.get(f"{BASE}/api/v1/keywords", json={"keywords": []})
    aioclient_mock.get(f"{BASE}/api/v1/files", json={"files": []})
    aioclient_mock.get(f"{BASE}/api/v1/events", text="")
    aioclient_mock.put(f"{BASE}/api/v1/editor/settings", status=404, json={"detail": "Not Found"})
    entry = MockConfigEntry(domain="theframe", data={"base_url": BASE})
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert hass.states.get("sensor.the_frame_current_image") is not None


async def test_ignored_keywords_are_sent_again_when_the_addon_comes_back(hass, addon):
    """an add-on restarted or updated after setup gets the ignored keywords on the next event stream connect"""
    from pytest_homeassistant_custom_component.common import MockConfigEntry

    connected = asyncio.Event()

    async def events(self):
        yield "status", STATUS                                         # the stream (re)connects
        connected.set()
        await asyncio.Event().wait()

    with patch("custom_components.theframe.api.TheFrameApi.events", events):
        entry = MockConfigEntry(domain="theframe", data={"base_url": BASE}, options={"ignore_keywords": ["TheFrame"]})
        entry.add_to_hass(hass)
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
        await asyncio.wait_for(connected.wait(), 5)
        for _ in range(10):
            await asyncio.sleep(0)
        # once at setup, once when the event stream connected
        assert calls(addon, "PUT", "/api/v1/editor/settings") == [{"hidden_keywords": ["TheFrame"]}] * 2
        assert await hass.config_entries.async_unload(entry.entry_id)


async def test_photo_storage_sensor_appears_once_the_tv_reports_it(hass, setup_entry):
    entity_id = "sensor.the_frame_free_photo_storage"
    assert hass.states.get(entity_id) is None               # older TVs never report it
    coordinator = hass.data["theframe"][setup_entry.entry_id]["coordinator"]
    for free in (1_500_000_000, 1_400_000_000):
        status = {**STATUS, "photo_storage": {"free": free, "system_low": False}}
        coordinator.async_set_updated_data({**coordinator.data, "status": status})
        await hass.async_block_till_done()
    state = hass.states.get(entity_id)
    assert (float(state.state), state.attributes["unit_of_measurement"]) == (1400, "MB")


async def test_full_storage_becomes_a_repair_issue_until_a_sync_works(hass, setup_entry):
    issues = ir.async_get(hass)
    issue_id = f"sync_problem_{setup_entry.entry_id}"
    coordinator = hass.data["theframe"][setup_entry.entry_id]["coordinator"]

    def job(**fields):
        status = {**STATUS, "job": {**STATUS["job"], **fields}}
        coordinator.async_set_updated_data({**coordinator.data, "status": status})
        return issues.async_get_issue("theframe", issue_id)

    assert job(error="connection dropped", error_code=None) is None     # retried, nothing to do for the user
    issue = job(error="storage is full", error_code="insufficient_space", warning="2 images need 9 MB")
    assert issue.translation_placeholders == {"message": "storage is full"}
    assert job(state="running") is not None                             # a retry does not make it flicker
    assert job(state="done") is None
    assert job(state="running", warning="2 images need 9 MB") is not None
    assert await hass.config_entries.async_unload(setup_entry.entry_id)
    assert issues.async_get_issue("theframe", issue_id) is None


async def test_picture_mode_select(hass, setup_entry, addon):
    entity_id = "select.the_frame_picture_mode"
    assert hass.states.get(entity_id) is None               # the TV has not reported one
    coordinator = hass.data["theframe"][setup_entry.entry_id]["coordinator"]

    async def push(**fields):
        coordinator.async_set_updated_data({**coordinator.data, "status": {**STATUS, **fields}})
        await hass.async_block_till_done()

    async def select(option):
        await hass.services.async_call("select", "select_option", {"entity_id": entity_id, "option": option}, blocking=True)

    await push(picture_mode="art")
    assert hass.states.get(entity_id).state == "Art"

    path = "/api/v1/picture_mode"
    addon.put(BASE + path, json={"picture_mode": "photo"})
    await select("Photo")
    assert calls(addon, "PUT", path) == [{"mode": "photo"}]
    assert hass.states.get(entity_id).state == "Photo"

    addon.clear_requests()
    addon.put(BASE + path, status=502, json={"error": {"code": "tv_error", "message": "no answer"}})
    with pytest.raises(HomeAssistantError, match="no answer"):
        await select("Art")
    assert hass.states.get(entity_id).state == "Photo"

    await push(picture_mode="photo", power_state="standby")
    assert hass.states.get(entity_id).state == "unavailable"
