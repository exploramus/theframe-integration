"""Deleting images from the library: off the TV, out of every list, not synced again, restorable."""

import asyncio
import os

import pytest
from fastapi.testclient import TestClient

from test_addon_scenarios import recorded, sync, write_image


@pytest.fixture
def library(addon):
    """three uploaded images and a manual collection with all of them"""
    for name in ("a.jpg", "b.jpg", "c.jpg"):
        write_image(addon.images, name, ["Sea"])
    addon.check()
    assert sync(addon) == "done"
    addon.client.put("/api/v1/collections/Trip", json={"files": ["a.jpg", "b.jpg", "c.jpg"]})
    return addon


def delete(addon, *files):
    return addon.client.post("/api/v1/files/delete", json={"files": list(files)},
                             headers={"X-Remote-User-Display-Name": "Kim"})


def listed(addon):
    return [f["file_name"] for f in addon.client.get("/api/v1/files").json()["files"]]


def trip(addon):
    return next(c for c in addon.client.get("/api/v1/collections").json()["collections"] if c["name"] == "Trip")


def deleted_list(addon):
    return [f["file_name"] for f in addon.client.get("/api/v1/files/deleted").json()["files"]]


def test_deleted_image_leaves_library_and_tv_and_is_not_synced_again(library):
    content_id = recorded(library)["b.jpg"]
    write_image(library.images, "new.jpg")          # waits for the user's next sync

    response = delete(library, "b.jpg", "unknown.jpg")
    assert (response.status_code, response.json()) == (200, {"deleted": ["b.jpg"]})
    assert listed(library) == ["a.jpg", "c.jpg"]
    assert (trip(library)["files"], trip(library)["missing"]) == (["a.jpg", "c.jpg"], [])
    library.check()
    assert content_id not in library.tv.photos
    assert len(library.tv.uploaded) == 3            # deleting does not upload anything

    assert (library.images / "b.jpg").exists()      # a mirrored folder would bring it back anyway
    assert sync(library) == "done"
    assert sorted(recorded(library)) == ["a.jpg", "c.jpg", "new.jpg"]
    entry = library.client.get("/api/v1/files/deleted").json()["files"][0]
    assert (entry["file_name"], entry["deleted_by"]) == ("b.jpg", "Kim")


def test_image_deleted_while_the_tv_is_off_is_removed_in_art_mode(library):
    content_id = recorded(library)["a.jpg"]
    library.tv.power = "off"
    library.check()
    assert delete(library, "a.jpg").status_code == 200
    library.check()
    assert content_id in library.tv.photos
    library.tv.power = "art"
    library.check()
    library.check()
    assert content_id not in library.tv.photos
    assert library.controller.job.state == "done"   # no sync was needed for it


def test_restore_puts_the_image_back_at_its_place(library):
    delete(library, "b.jpg")
    library.check()
    response = library.client.post("/api/v1/files/restore", json={"files": ["b.jpg"]})
    assert response.json() == {"restored": ["b.jpg"], "upload": ["b.jpg"]}
    assert sync(library) == "done"
    assert trip(library)["files"] == ["a.jpg", "b.jpg", "c.jpg"]
    assert trip(library)["missing"] == []
    assert recorded(library)["b.jpg"] in library.tv.photos
    assert deleted_list(library) == []


def test_restore_before_the_tv_removed_it_needs_no_upload(library):
    library.tv.power = "off"
    library.check()
    before = recorded(library)["b.jpg"]
    delete(library, "b.jpg")
    response = library.client.post("/api/v1/files/restore", json={"files": ["b.jpg"]})
    assert response.json() == {"restored": ["b.jpg"], "upload": []}
    library.tv.power = "art"
    library.check()
    library.check()
    assert recorded(library)["b.jpg"] == before
    assert before in library.tv.photos


def test_restored_while_the_tv_removes_it_is_uploaded_again(library):
    controller, tv = library.controller, library.tv
    old = recorded(library)["b.jpg"]
    remove = tv.delete_list

    async def restored_meanwhile(content_ids):
        controller.restore_files(["b.jpg"], "Kim")
        return await remove(content_ids)

    tv.delete_list = restored_meanwhile
    controller.delete_files(["b.jpg"], "Kim")
    library.check()
    assert old not in tv.photos
    assert recorded(library)["b.jpg"] in tv.photos


def test_deleted_during_a_sync_is_not_uploaded(library):
    """a changed file is uploaded again; deleted after the sync found it, it must not come back"""
    controller = library.controller
    write_image(library.images, "b.jpg", ["Changed"])

    os.utime(library.images / "b.jpg", (1, 1))

    async def delete_meanwhile(files):
        controller.delete_files(["b.jpg"], "Kim")

    controller.wait_for_files = delete_meanwhile
    assert sync(library) == "done"
    library.check()
    assert sorted(recorded(library)) == ["a.jpg", "c.jpg"]
    assert len(library.tv.photos) == 2


def test_failed_removal_is_retried(library):
    content_id = recorded(library)["a.jpg"]
    remove = library.tv.delete_list

    async def fail(content_ids):
        raise RuntimeError("no answer")

    library.tv.delete_list = fail
    delete(library, "a.jpg")
    library.check()
    assert library.controller.deleted_on_tv() == {"a.jpg": content_id}
    library.tv.delete_list = remove
    library.controller._remove_retry_after = 0
    library.check()
    assert library.controller.deleted_on_tv() == {}
    assert content_id not in library.tv.photos


def test_deleting_the_image_on_the_tv_moves_the_slideshow_on(library):
    library.client.put("/api/v1/slideshow", json={"collection": "Trip", "enabled": True})
    library.client.post("/api/v1/slideshow/next")
    library.client.post("/api/v1/slideshow/next")
    assert library.client.get("/api/v1/status").json()["current_file"] == "b.jpg"
    delete(library, "b.jpg")
    library.check()
    assert library.client.get("/api/v1/status").json()["current_file"] == "c.jpg"


def test_deleted_images_survive_a_restart(library, theframe, tmp_path):
    delete(library, "b.jpg")
    again = theframe.TheFrameController(options_file=str(tmp_path / "options.json"))
    client = TestClient(again.app)
    assert [f["file_name"] for f in client.get("/api/v1/files/deleted").json()["files"]] == ["b.jpg"]
    assert "b.jpg" not in again.get_folder_files()
    assert "b.jpg" not in again.tv_files


def test_image_gone_from_the_folder_cannot_be_restored(library):
    delete(library, "b.jpg")
    library.check()
    (library.images / "b.jpg").unlink()
    assert deleted_list(library) == []
    response = library.client.post("/api/v1/files/restore", json={"files": ["b.jpg"]})
    assert (response.status_code, response.json()["error"]["code"]) == (404, "not_found")
    write_image(library.images, "b.jpg")            # the cloud mirror brings it back: still deleted
    assert sync(library) == "done"
    assert "b.jpg" not in recorded(library)
    assert deleted_list(library) == ["b.jpg"]


def test_unknown_image_and_empty_list_are_refused(library):
    assert delete(library, "nope.jpg").status_code == 404
    assert delete(library).status_code == 422
    assert asyncio.run(library.controller.file_items())
