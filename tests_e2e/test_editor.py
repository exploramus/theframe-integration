"""End-to-end tests of the collections editor in a real browser (Playwright), against the add-on served over
HTTP with the fake TV. Run with `pytest tests_e2e`; skipped where Playwright is not installed."""

import io
import json
import threading
import time

import httpx
import pytest
import uvicorn
from PIL import Image

pytest.importorskip("playwright")
from playwright.sync_api import expect  # noqa: E402

PHOTOS = [
    # file name, title, keywords, capture time, place
    ("sea_1.jpg", "Harbour at dawn", ["Sea"], "2026:07:01 06:10:00", "Hamburg, Deutschland"),
    ("sea_2.jpg", "Dunes", ["Sea", "Sky"], "2026:07:02 12:00:00", "Ameland, Nederland"),
    ("forest.jpg", "Old beech", ["Forest"], "2026:05:20 15:30:00", "Hamburg, Deutschland"),
    ("city.jpg", "Chilehaus", ["Architecture"], "2026:08:15 12:16:09", "Hamburg, Deutschland"),
]


def write_photo(folder, name, title, keywords, taken, colour):
    exif = Image.Exif()
    exif.get_ifd(0x8769)[0x9003] = taken
    items = "".join("<rdf:li>{}</rdf:li>".format(k) for k in keywords)
    xmp = ('<x:xmpmeta xmlns:x="adobe:ns:meta/"><rdf:RDF xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#">'
           '<rdf:Description xmlns:dc="http://purl.org/dc/elements/1.1/">'
           '<dc:title><rdf:Alt><rdf:li xml:lang="x-default">{}</rdf:li></rdf:Alt></dc:title>'
           '<dc:subject><rdf:Bag>{}</rdf:Bag></dc:subject></rdf:Description></rdf:RDF></x:xmpmeta>').format(title, items)
    buf = io.BytesIO()
    Image.new("RGB", (320, 180), colour).save(buf, format="JPEG", exif=exif)
    (folder / name).write_bytes(buf.getvalue() + xmp.encode())


@pytest.fixture
def served(addon):
    """the add-on with four synced photos on a free local port"""
    controller = addon.controller
    controller.monitor.interval = controller.monitor.interval_events = 0.05
    controller.monitor.interval_max = 0.2
    for i, (name, title, keywords, taken, _) in enumerate(PHOTOS):
        write_photo(addon.images, name, title, keywords, taken, (60 * i, 120, 200 - 40 * i))
    server = uvicorn.Server(uvicorn.Config(controller.app, host="127.0.0.1", port=0, log_level="warning",
                                           timeout_graceful_shutdown=1))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    deadline = time.monotonic() + 10
    while not server.started:
        assert time.monotonic() < deadline, "add-on did not start"
        time.sleep(0.02)
    base = "http://127.0.0.1:{}".format(server.servers[0].sockets[0].getsockname()[1])
    http = httpx.Client(base_url=base, timeout=10)
    assert http.post("/api/v1/sync").status_code == 202
    while http.get("/api/v1/status").json()["job"]["state"] != "done":
        assert time.monotonic() < deadline + 10, "sync did not finish"
        time.sleep(0.05)
    for name, *_, place in PHOTOS:             # place names come from OpenStreetMap; set them directly
        controller.tv_files[name]["meta"]["place"] = place
    controller.write_program_data()
    yield base, http
    server.should_exit = True
    thread.join(5)


def api_collections(http):
    return {c["name"]: c for c in http.get("/api/v1/collections").json()["collections"]}


def open_editor(page, base):
    page.goto(base + "/editor/")
    expect(page.locator("#grid .tile")).to_have_count(len(PHOTOS))
    expect(page.locator("#sync-state")).to_have_text("All changes saved")


def new_collection(page, name, kind="manual"):
    page.get_by_role("button", name="New collection").click()
    page.locator("#dialog input[name=name]").fill(name)
    page.locator("#dialog input[value={}]".format(kind)).check()
    page.get_by_role("button", name="Create").click()
    expect(page.locator("#collection-name")).to_have_text(name)


def tile(page, title):
    return page.locator("#grid .tile", has_text=title)


def filmstrip_files(page):
    return page.locator("#filmstrip li").evaluate_all("items => items.map(i => i.dataset.file)")


def drag(page, source, target, position, first):
    """native drag and drop, as SortableJS uses it on desktop; Playwright's simulated native drag is
    occasionally lost in WebKit on Linux, so try up to three times until `first` leads the strip"""
    for _ in range(3):
        source.drag_to(target, target_position=position)
        if page.locator("#filmstrip li").first.get_attribute("data-file") == first:
            return
        page.wait_for_timeout(300)


def wait_saved(page):
    expect(page.locator("#sync-state")).to_have_text("All changes saved")


def test_root_redirects_to_the_editor(served):
    base, http = served
    response = http.get("/", follow_redirects=False)
    assert (response.status_code, response.headers["location"]) == (307, "editor/")


def test_editor_files_are_checked_for_updates_on_every_load(served):
    _, http = served
    for path in ("/editor/", "/editor/editor.js", "/editor/editor.css"):
        response = http.get(path)
        assert response.headers["cache-control"] == "no-cache", path
        assert http.get(path, headers={"If-None-Match": response.headers["etag"]}).status_code == 304


def test_long_press_on_the_order_strip_does_not_open_the_image_menu(served, page):
    """iOS opens the share menu on a long press on an image; the strip must leave long presses to dragging"""
    base, _ = served
    open_editor(page, base)
    new_collection(page, "Touch")
    tile(page, "Dunes").click()
    wait_saved(page)
    item = page.locator("#filmstrip li").first
    assert item.locator("img").get_attribute("draggable") == "false"
    assert item.locator("img").evaluate("e => getComputedStyle(e).pointerEvents") == "none"
    assert item.evaluate("e => getComputedStyle(e).userSelect") == "none"
    callout = item.evaluate("e => getComputedStyle(e).webkitTouchCallout")
    assert callout in ("none", None), callout        # only WebKit knows the property
    box = item.locator(".handle").bounding_box()
    assert box["width"] >= 28 and box["height"] >= 28


def test_create_a_collection_add_and_reorder(served, page):
    base, http = served
    open_editor(page, base)
    new_collection(page, "Summer")

    for title in ["Dunes", "Chilehaus", "Harbour at dawn"]:
        tile(page, title).click()
    wait_saved(page)
    assert filmstrip_files(page) == ["sea_2.jpg", "city.jpg", "sea_1.jpg"]
    assert api_collections(http)["Summer"]["files"] == ["sea_2.jpg", "city.jpg", "sea_1.jpg"]

    # drag the last image to the front
    drag(page, page.locator("#filmstrip li[data-file='sea_1.jpg'] .handle"),
         page.locator("#filmstrip li[data-file='sea_2.jpg']"), {"x": 5, "y": 40}, first="sea_1.jpg")
    wait_saved(page)
    expect(page.locator("#filmstrip li").first).to_have_attribute("data-file", "sea_1.jpg")
    assert api_collections(http)["Summer"]["files"] == ["sea_1.jpg", "sea_2.jpg", "city.jpg"]

    # keyboard: Alt+→ moves the focused image one step
    page.locator("#filmstrip li[data-file='sea_1.jpg']").focus()
    page.keyboard.press("Alt+ArrowRight")
    wait_saved(page)
    assert api_collections(http)["Summer"]["files"] == ["sea_2.jpg", "sea_1.jpg", "city.jpg"]

    # clicking a selected tile removes it; Undo brings it back
    tile(page, "Chilehaus").click()
    wait_saved(page)
    assert api_collections(http)["Summer"]["files"] == ["sea_2.jpg", "sea_1.jpg"]
    page.get_by_role("button", name="Undo").click()
    expect(page.locator("#filmstrip li")).to_have_count(3)
    assert api_collections(http)["Summer"]["files"] == ["sea_2.jpg", "sea_1.jpg", "city.jpg"]


def test_sort_once_and_move_selected(served, page):
    base, http = served
    open_editor(page, base)
    new_collection(page, "All")
    page.get_by_role("button", name="Add all results").click()
    wait_saved(page)

    page.locator("#sort").select_option("taken")
    wait_saved(page)
    assert api_collections(http)["All"]["files"] == ["forest.jpg", "sea_1.jpg", "sea_2.jpg", "city.jpg"]

    page.locator("#filmstrip li[data-file='city.jpg']").click()
    page.locator("#filmstrip li[data-file='sea_2.jpg']").click(modifiers=["Shift"])
    page.get_by_role("button", name="Move to start").click()
    wait_saved(page)
    assert api_collections(http)["All"]["files"] == ["sea_2.jpg", "city.jpg", "forest.jpg", "sea_1.jpg"]


def test_search_by_text_keyword_place_and_date(served, page):
    base, http = served
    open_editor(page, base)
    tiles = page.locator("#grid .tile")

    page.locator("#search-text").fill("chile")
    expect(tiles).to_have_count(1)
    page.locator("#search-text").fill("")

    page.locator("#search-keywords .chip", has_text="Sea").click()
    expect(tiles).to_have_count(2)
    page.locator("#search-place").select_option("Ameland, Nederland")
    expect(tiles).to_have_count(1)
    page.locator("#search-place").select_option("")
    page.locator("#search-keywords .chip", has_text="Sea").click()

    page.locator("#search-from").fill("2026-07-01")
    page.locator("#search-to").fill("2026-07-31")
    page.locator("#search-to").dispatch_event("change")
    page.locator("#search-from").dispatch_event("change")
    expect(tiles).to_have_count(2)


def test_keyword_collection(served, page):
    base, http = served
    open_editor(page, base)
    new_collection(page, "Seaside", kind="keywords")
    page.locator("#keyword-editor-chips .chip", has_text="Sea").click()
    wait_saved(page)
    assert api_collections(http)["Seaside"]["keywords"] == ["Sea"]
    expect(page.locator("#grid .tile.in")).to_have_count(2)
    expect(page.locator("#filmstrip-panel")).to_be_hidden()


def test_keyword_collection_opens_on_its_own_images(served, page):
    base, http = served
    http.put("/api/v1/collections/Seaside", json={"keywords": ["Sea"]})
    http.put("/api/v1/collections/Picks", json={"files": ["forest.jpg"]})
    open_editor(page, base)
    tiles = page.locator("#grid .tile")

    page.locator("#collection-list button", has_text="Seaside").click()
    expect(page.locator("#search-scope")).to_have_value("in")
    expect(tiles).to_have_count(2)                                   # only the Sea images
    expect(page.locator("#result-count")).to_have_text("2 of 4 images")
    page.locator("#search-scope").select_option("all")              # all images one choice away
    expect(tiles).to_have_count(4)
    page.locator("#search-scope").select_option("in")

    page.locator("#collection-list button", has_text="Picks").click()   # manual: back to all, to pick from
    expect(page.locator("#search-scope")).to_have_value("all")
    expect(tiles).to_have_count(4)

    page.locator("#search-scope").select_option("out")              # a scope chosen by hand stays
    page.locator("#collection-list button", has_text="Seaside").click()
    page.locator("#collection-list button", has_text="Picks").click()
    expect(page.locator("#search-scope")).to_have_value("all")      # ... except after a keyword collection
    page.locator("#search-scope").select_option("out")
    page.reload()                                                    # the opened collection is remembered
    page.locator("#collection-list button", has_text="Seaside").click()
    expect(page.locator("#search-scope")).to_have_value("in")


def test_collection_keywords_and_search_filter_are_told_apart(served, page):
    base, http = served
    http.put("/api/v1/collections/Seaside", json={"keywords": ["Sea"]})
    open_editor(page, base)
    page.locator("#collection-list button", has_text="Seaside").click()
    expect(page.locator(".filter-row")).to_contain_text("Filter by keyword:")
    collection_chip = page.locator("#keyword-editor-chips .chip", has_text="Sea")
    expect(collection_chip).to_have_attribute("aria-pressed", "true")
    filter_chip = page.locator("#search-keywords .chip", has_text="Sea")
    filter_chip.click()
    expect(filter_chip).to_have_attribute("aria-pressed", "true")
    background = "e => getComputedStyle(e).backgroundColor"
    assert collection_chip.evaluate(background) != filter_chip.evaluate(background)


def test_changes_from_another_user_appear_live(served, browser):
    base, http = served
    anna, ben = browser.new_page(), browser.new_page()
    open_editor(anna, base)
    new_collection(anna, "Shared")
    open_editor(ben, base)
    ben.locator("#collection-list button", has_text="Shared").click()

    tile(anna, "Old beech").click()
    expect(ben.locator("#filmstrip li")).to_have_count(1)
    http.post("/api/v1/collections/changes", json={
        "id": "from-elsewhere", "change": "add", "collection": api_collections(http)["Shared"]["id"],
        "files": ["city.jpg"], "after": None})
    expect(anna.locator("#filmstrip li").first).to_have_attribute("data-file", "city.jpg")
    expect(ben.locator("#filmstrip li").first).to_have_attribute("data-file", "city.jpg")


def test_changes_made_offline_are_sent_on_reconnect(served, page, context):
    base, http = served
    open_editor(page, base)
    new_collection(page, "Offline")

    context.set_offline(True)
    tile(page, "Dunes").click()
    tile(page, "Old beech").click()
    expect(page.locator("#filmstrip li")).to_have_count(2)        # shown at once
    expect(page.locator("#sync-state")).to_contain_text("Offline")
    expect(page.locator("#sync-state")).to_contain_text("2 changes waiting")
    assert api_collections(http)["Offline"]["files"] == []
    assert len(json.loads(page.evaluate("localStorage.getItem('theframe-editor-queue')"))) == 2

    context.set_offline(False)
    wait_saved(page)
    assert api_collections(http)["Offline"]["files"] == ["sea_2.jpg", "forest.jpg"]


def test_delete_and_restore(served, page):
    base, http = served
    open_editor(page, base)
    new_collection(page, "Temporary")
    tile(page, "Dunes").click()
    wait_saved(page)

    page.get_by_role("button", name="Delete", exact=True).click()
    page.locator("#dialog-ok").click()
    expect(page.locator("#collection-header")).to_be_hidden()
    assert "Temporary" not in api_collections(http)

    page.locator("#deleted summary").click()
    page.locator("#deleted-list li", has_text="Temporary").get_by_role("button", name="Restore").click()
    expect(page.locator("#collection-name")).to_have_text("Temporary")
    assert api_collections(http)["Temporary"]["files"] == ["sea_2.jpg"]


def test_tiles_keep_their_height_when_the_grid_is_too_short(served, page):
    """many images (or a short window) must scroll the grid, not squash its rows"""
    base, _ = served
    page.set_viewport_size({"width": 1000, "height": 280})
    open_editor(page, base)
    heights = page.locator("#grid .tile").evaluate_all("els => els.map(e => e.getBoundingClientRect().height)")
    assert min(heights) > 100, heights
    assert page.locator("#grid").evaluate("g => g.scrollHeight > g.clientHeight")


def test_play_on_tv(served, page):
    base, http = served
    open_editor(page, base)
    new_collection(page, "Harbour")
    tile(page, "Harbour at dawn").click()
    wait_saved(page)
    page.get_by_role("button", name="Play on TV").click()
    expect(page.locator(".toast", has_text="Playing Harbour on the TV")).to_be_visible()
    expect(page.locator(".toast.error")).to_have_count(0)
    expect(page.locator("#collection-list .playing")).to_have_text("Harbour1")
    slideshow = http.get("/api/v1/status").json()["slideshow"]
    assert (slideshow["collection"], slideshow["enabled"]) == ("Harbour", True)

    tile(page, "Dunes").click()                      # still editable while it plays
    wait_saved(page)
    assert api_collections(http)["Harbour"]["files"] == ["sea_1.jpg", "sea_2.jpg"]
    new_collection(page, "Forest")                   # and the list still switches
    page.locator("#collection-list button", has_text="Harbour").click()
    expect(page.locator("#collection-name")).to_have_text("Harbour")


def test_new_collection_with_the_name_of_a_deleted_one(served, page):
    """delete a playing keyword collection, create a manual one with its name, restore the old one"""
    base, http = served
    open_editor(page, base)
    new_collection(page, "Shades", kind="keywords")
    page.locator("#keyword-editor-chips button", has_text="Sea").click()
    wait_saved(page)
    page.get_by_role("button", name="Play on TV").click()            # 1.6.0 broke the list from here on
    expect(page.locator(".toast", has_text="Playing Shades")).to_be_visible()
    page.get_by_role("button", name="Delete", exact=True).click()
    page.locator("#dialog-ok").click()
    expect(page.locator("#collection-header")).to_be_hidden()

    new_collection(page, "Shades")                                   # manual, same name
    expect(page.locator("#collection-list button", has_text="Shades")).to_have_count(1)
    tile(page, "Dunes").click()
    wait_saved(page)

    page.locator("#deleted summary").click()
    page.locator("#deleted-list li", has_text="Shades").get_by_role("button", name="Restore").click()
    expect(page.locator("#collection-name")).to_have_text("Shades (restored)")
    expect(page.locator("#collection-list button")).to_have_count(2)
    collections = api_collections(http)
    assert collections["Shades"]["files"] == ["sea_2.jpg"]
    assert (collections["Shades (restored)"]["kind"], collections["Shades (restored)"]["keywords"]) == ("keywords", ["Sea"])
    expect(page.locator(".toast.error")).to_have_count(0)


def test_restore_a_collection_from_before_the_history(served, page, addon):
    """collections converted from 1.5 have no history entry for their first revision"""
    base, http = served
    cid = http.put("/api/v1/collections/Shades", json={"keywords": ["Sea"]}).json()["id"]
    addon.controller.history.entries.pop(cid)                        # as after the conversion from 1.5
    open_editor(page, base)
    page.locator("#collection-list button", has_text="Shades").click()
    page.get_by_role("button", name="Delete", exact=True).click()
    page.locator("#dialog-ok").click()
    expect(page.locator("#collection-header")).to_be_hidden()
    expect(page.locator(".toast", has_text="was deleted by")).to_have_count(0)   # own delete: no notice

    new_collection(page, "Shades")
    expect(page.locator("#collection-list button", has_text="Shades")).to_have_count(1)
    page.locator("#deleted summary").click()
    page.locator("#deleted-list li", has_text="Shades").get_by_role("button", name="Restore").click()
    expect(page.locator("#collection-name")).to_have_text("Shades (restored)")
    expect(page.locator("#collection-list button")).to_have_count(2)
    expect(page.locator(".toast.error")).to_have_count(0)
    assert api_collections(http)["Shades (restored)"]["keywords"] == ["Sea"]


def test_hidden_keywords_are_not_offered(served, page):
    """the integration's ignored keywords (sent as hidden_keywords) stay out of the editor's keyword lists"""
    base, http = served
    http.put("/api/v1/collections/Old", json={"keywords": ["Sea", "Sky"]})
    open_editor(page, base)
    expect(page.locator("#search-keywords .chip", has_text="Sky")).to_have_count(1)
    http.put("/api/v1/editor/settings", json={"hidden_keywords": ["Sky"]})          # arrives as an event
    expect(page.locator("#search-keywords .chip", has_text="Sky")).to_have_count(0)
    page.locator("#collection-list button", has_text="Old").click()
    # a hidden keyword the collection still uses stays, so it can be removed
    expect(page.locator("#keyword-editor-chips .chip", has_text="Sky")).to_have_attribute("aria-pressed", "true")
    new_collection(page, "Fresh", kind="keywords")
    expect(page.locator("#keyword-editor-chips .chip", has_text="Sky")).to_have_count(0)
    page.reload()
    expect(page.locator("#search-keywords .chip", has_text="Sky")).to_have_count(0)


def test_enter_in_a_dialog_confirms_it(served, page):
    """Enter used to answer with the dialog's first button, Cancel, and nothing was created"""
    base, http = served
    open_editor(page, base)
    page.get_by_role("button", name="New collection").click()
    page.locator("#dialog input[name=name]").fill("nature")
    page.locator("#dialog input[name=name]").press("Enter")
    expect(page.locator("#collection-name")).to_have_text("nature")
    assert "nature" in api_collections(http)

    page.get_by_role("button", name="New collection").click()     # Escape after an OK must not create
    page.locator("#dialog input[name=name]").fill("natural")
    page.keyboard.press("Escape")
    expect(page.locator("#dialog")).not_to_have_attribute("open", "")
    page.get_by_role("button", name="New collection").click()     # neither must Cancel
    page.locator("#dialog input[name=name]").fill("natural")
    page.get_by_role("button", name="Cancel").click()
    page.get_by_role("button", name="New collection").click()     # an empty name is not sent
    page.locator("#dialog input[name=name]").press("Enter")
    expect(page.locator("#dialog")).to_have_attribute("open", "")
    page.keyboard.press("Escape")
    page.wait_for_timeout(300)
    assert list(api_collections(http)) == ["nature"]


def status(http):
    return http.get("/api/v1/status").json()


def until(check, seconds=10):
    deadline = time.monotonic() + seconds
    while not check():
        assert time.monotonic() < deadline, "condition not met in time"
        time.sleep(0.05)


def test_tv_strip_controls_the_slideshow(served, page):
    base, http = served
    http.put("/api/v1/collections/Coast", json={"files": ["sea_1.jpg", "sea_2.jpg", "city.jpg"]})
    http.put("/api/v1/slideshow", json={"collection": "Coast", "enabled": False})
    open_editor(page, base)
    strip = page.locator("#tv")
    expect(strip.locator("#tv-playing")).to_have_text("Slideshow paused: Coast · 3 images")

    strip.get_by_role("button", name="Play").click()
    expect(strip.get_by_role("button", name="Pause")).to_be_visible()
    assert status(http)["slideshow"]["enabled"] is True
    strip.get_by_role("button", name="Next image").click()
    expect(strip.locator("#tv-title")).to_have_text("Harbour at dawn")
    expect(strip.locator("#tv-image")).to_have_js_property("naturalWidth", 160)
    strip.get_by_role("button", name="Next image").click()
    expect(strip.locator("#tv-title")).to_have_text("Dunes")
    strip.get_by_role("button", name="Previous image").click()
    expect(strip.locator("#tv-title")).to_have_text("Harbour at dawn")

    strip.locator("#tv-interval").select_option("30")
    until(lambda: status(http)["slideshow"]["interval_minutes"] == 30)
    http.put("/api/v1/slideshow", json={"interval_minutes": 7, "enabled": False})    # changed in Home Assistant
    expect(strip.locator("#tv-interval")).to_have_value("7")
    expect(strip.get_by_role("button", name="Play")).to_be_visible()
    expect(page.locator(".toast.error")).to_have_count(0)


def test_tv_strip_outside_art_mode(served, addon, page):
    base, http = served
    http.put("/api/v1/slideshow", json={"keywords": ["Sea"], "mode": "keywords", "enabled": True})
    addon.tv.power = "tv"
    until(lambda: status(http)["power_state"] == "tv")
    open_editor(page, base)
    expect(page.locator("#tv-title")).to_have_text("TV is on, not in Art Mode")
    expect(page.locator("#tv-next")).to_be_disabled()
    expect(page.locator("#tv-play")).to_be_enabled()
    page.get_by_role("button", name="Sync images").click()
    expect(page.locator("#tv-sync-state")).to_have_text("Sync starts when the TV is in Art Mode")
    expect(page.locator("#tv-sync")).to_be_disabled()
    addon.tv.power = "art"
    expect(page.locator("#tv-sync-state")).to_contain_text("Synced ", timeout=15000)
    expect(page.locator("#tv-next")).to_be_enabled()


def test_sync_from_the_strip_adds_new_images(served, addon, page):
    base, _ = served
    open_editor(page, base)
    write_photo(addon.images, "lake.jpg", "Lake", ["Sea"], "2026:09:01 10:00:00", (10, 20, 30))
    page.get_by_role("button", name="Sync images").click()
    expect(tile(page, "Lake")).to_be_visible(timeout=10000)
    expect(page.locator("#tv-sync")).to_be_enabled()


def test_delete_images_and_restore_one(served, addon, page):
    base, http = served
    open_editor(page, base)
    new_collection(page, "Trip")
    for title in ("Dunes", "Chilehaus", "Old beech"):
        tile(page, title).click()
    wait_saved(page)

    page.get_by_role("button", name="Delete images…").click()
    expect(page.locator("#filmstrip-panel")).to_be_hidden()
    expect(page.locator("#delete-selected")).to_be_disabled()
    expect(page.locator("#delete")).to_be_disabled()         # the collection's own Delete
    tile(page, "Dunes").click()
    tile(page, "Chilehaus").click()
    expect(page.locator("#delete-count")).to_have_text("2 images selected")
    assert api_collections(http)["Trip"]["files"] == ["sea_2.jpg", "city.jpg", "forest.jpg"]    # picking changes nothing

    page.locator("#delete-selected").click()
    expect(page.locator("#dialog")).to_contain_text("Also leaves: Trip.")
    page.locator("#dialog-cancel").click()
    assert len(http.get("/api/v1/files").json()["files"]) == 4
    page.locator("#delete-selected").click()
    page.locator("#dialog-ok").click()

    expect(page.locator("#grid .tile")).to_have_count(2)
    expect(page.locator("#delete-bar")).to_be_hidden()
    assert filmstrip_files(page) == ["forest.jpg"]
    expect(page.locator("#filmstrip .missing")).to_have_count(0)
    until(lambda: len(addon.tv.photos) == 2)

    page.locator("#deleted-images summary").click()
    page.get_by_role("button", name="Restore Dunes").click()
    expect(tile(page, "Dunes")).to_be_visible(timeout=10000)
    expect(page.locator("#filmstrip li")).to_have_count(2)
    assert filmstrip_files(page) == ["sea_2.jpg", "forest.jpg"]
    expect(page.locator("#deleted-images-list li")).to_have_count(1)
    expect(page.locator(".toast.error")).to_have_count(0)


def test_strip_and_delete_bar_fit_on_a_phone(served, page):
    base, _ = served
    page.set_viewport_size({"width": 375, "height": 700})
    open_editor(page, base)
    page.get_by_role("button", name="Delete images…").click()
    tile(page, "Dunes").click()
    for element in ("#tv-previous", "#tv-next", "#tv-interval", "#tv-sync", "#delete-selected", "#delete-cancel"):
        box = page.locator(element).bounding_box()
        assert box["x"] >= 0 and box["x"] + box["width"] <= 375, element
    assert page.evaluate("document.documentElement.scrollWidth") <= 375
    expect(page.locator("#delete-selected")).to_be_in_viewport()


def test_late_answer_does_not_hide_a_newer_change(served, page):
    """the answer to the strip's request arrives after someone else's later change was announced"""
    base, http = served
    http.put("/api/v1/slideshow", json={"mode": "keywords", "keywords": ["Sea"]})
    open_editor(page, base)
    interval = page.locator("#tv-interval")
    expect(interval).to_have_value("2")

    def answer_late(route):
        response = route.fetch()
        http.put("/api/v1/slideshow", json={"interval_minutes": 7})
        page.wait_for_function("document.querySelector('#tv-interval').value === '7'")
        route.fulfill(response=response)

    page.route("**/api/v1/slideshow", answer_late)
    with page.expect_response("**/api/v1/slideshow"):
        interval.select_option("30")
    expect(interval).to_be_enabled()
    expect(page.locator("#tv-play")).to_be_enabled()
    page.wait_for_timeout(300)
    expect(interval).to_have_value("7")
