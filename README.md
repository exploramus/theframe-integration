# The Frame Controller for Home Assistant

Run a Samsung The Frame in Art Mode from Home Assistant: keep a folder of your own images in sync with the TV, run slideshows by keyword or as playlists, and see in real time what the TV shows — on dashboards, in automations and in Apple Home.

The project has two parts, released together with the same version:

| Part | What it does | Install from |
| --- | --- | --- |
| **Add-on** ([`theframe_controller/`](theframe_controller/)) | The engine: connection to the TV, image sync, slideshow and its timer, real-time status, HTTP API | Home Assistant add-on store (this repository) |
| **Integration** ([`custom_components/theframe/`](custom_components/theframe/)) | Home Assistant entities, actions and media browser on top of the add-on | HACS (this repository) |

The add-on works on its own through its API; the integration needs the add-on.

## Features

- **Image sync** — new images in your folder appear on the TV, changed ones are re-uploaded, deleted ones removed. Runs in the background; if the TV is off the sync waits for Art Mode.
- **Keyword slideshows** — one switch per keyword from your images' metadata (Photos, Lightroom); turn on the ones you want to see.
- **Playlists** — an ordered list of images with `theframe.play_files`.
- **Collections** — named presets (a keyword set or a playlist), picked from one select; one tile in Apple Home instead of a switch per keyword.
- **Collections editor** — *Frame Collections* in Home Assistant's sidebar: pick images with search by keyword, place, title and date, arrange their order by drag and drop, with live updates for several users, undo and history. It also controls the slideshow and the image sync, and deletes images from the library and the TV.
- **Real-time status** — Art Mode, power state and the current image within about a second, pushed by the TV.
- **Live image** of what the TV shows, for dashboards, with title, date and place from the image files.
- **Media browser** — browse your images with thumbnails, by keyword, and show one on the TV.
- **Apple Home** — slideshow, keywords and interval through Home Assistant's HomeKit bridge.
- **Settings survive restarts** — the add-on owns the slideshow state.

Tested with a 2022 The Frame (GQ55LS03B); uses [samsungframetv](https://pypi.org/project/samsungframetv/) 4.4.

## Installation

**1. Add-on.** **Settings → Add-ons → Add-on Store → ⋮ → Repositories**, add `https://github.com/exploramus/theframe-integration`, install **The Frame Controller**, enter the TV's IP address and start it. On the first connection press **Allow** on the TV. The add-on's **Documentation** tab ([DOCS.md](theframe_controller/DOCS.md)) describes all options.

**2. Integration.** In HACS add this repository as a custom repository (category *Integration*) and install **The Frame Controller**, or copy `custom_components/theframe/` to `<config>/custom_components/`. Restart Home Assistant, then **Settings → Devices & Services → Add Integration → The Frame Controller** and enter the add-on URL, usually `http://homeassistant.local:5000`.

Keep both at the same version; updates arrive through the add-on store and HACS.

## Entities

| Entity | Purpose |
| --- | --- |
| `select.the_frame_collection` | Load a collection (named keyword set or playlist); empty while the slideshow was changed by hand |
| `switch.the_frame_slideshow` | Slideshow timer on/off |
| `switch.the_frame_art_<keyword>` | One per keyword; the slideshow shows images with any active keyword. Created automatically; umlauts become `ae`/`oe`/`ue` (`Blüte` → `bluete`) |
| `number.the_frame_slideshow_interval` | Minutes per image (1–30) |
| `select.the_frame_slideshow_interval` | The same as a choice (1, 2, 3, 5, 10, 15, 20, 30 min) — Apple Home shows it as one switch per option |
| `select.the_frame_picture_mode` | The TV's picture mode for Art Mode, `Art` or `Photo`; one setting for all images. 2022 and later TVs whose art API has it; appears once the TV is on |
| `button.the_frame_sync_files` | Sync the image folder with the TV |
| `button.the_frame_next_image`, `button.the_frame_previous_image` | Step through the slideshow |
| `image.the_frame_current_image` | Picture of what the TV shows, for picture cards |
| `sensor.the_frame_current_image` | Content ID of the current image; file name, keywords, title, description, capture time (`taken`), place and position as attributes |
| `sensor.the_frame_image_count` | Images uploaded by the add-on |
| `sensor.the_frame_sync` | Sync state: `idle`, `queued` (waiting for Art Mode), `running`, `done`; progress, `error` and `warning` as attributes |
| `sensor.the_frame_free_photo_storage` | Storage the TV has left for uploaded photos; only on TVs with art API 6.0 (2022 Frame: firmware from November 2026), appears once the TV is on |
| `sensor.the_frame_slideshow_position` | Position in the slideshow (disabled by default) |
| `binary_sensor.the_frame_in_art_mode` | TV is in Art Mode |
| `binary_sensor.the_frame_sync_pending` | A sync is waiting for Art Mode |
| `media_player.the_frame_player` | Target for **Play** in the media browser; next/previous |

Actions: `theframe.show_file`, `theframe.show_image`, `theframe.sync_files`, `theframe.next`, `theframe.previous`, `theframe.play_files`, `theframe.save_collection`, `theframe.delete_collection` (details in **Developer Tools → Actions**).

## Slideshows

The slideshow is either in **keyword mode** or in **playlist mode**; switching is always a replacement:

- **Keyword mode:** turn on one or more `switch.the_frame_art_*`. The slideshow shows every image with any of these keywords.
- **Playlist mode:** call `theframe.play_files` with an ordered list of file names. The keyword switches show off while a playlist runs; turning one on goes back to keyword mode.

In both modes the slideshow switch, the interval, the next/previous buttons and the media player work the same way. The timer pauses outside Art Mode and during a sync.

### Collections

A collection is a named slideshow: a set of keywords or a playlist. Pick one with `select.the_frame_collection` and the slideshow loads it, starting at its first image. Changing keywords or calling `play_files` by hand leaves the collection (the select shows nothing). Collections are kept by the add-on and survive restarts.

The easiest way to make and change collections is **Frame Collections** in the sidebar, the add-on's collections editor: search images by keyword, place, title and date, pick them, drag them into order, and undo or restore earlier versions. The add-on's documentation ([DOCS.md](theframe_controller/DOCS.md#collections-editor)) describes it. In scripts and automations, use the actions below.

In actions, save the current slideshow under a name, or give keywords or files directly:

```yaml
action: theframe.save_collection
data:
  name: Sea and Sky
  keywords: [Himmel, ShoreShades]
```

```yaml
action: theframe.save_collection
data:
  name: Ameland
  file_names: ["DSC_3218.jpeg", "DSC_3288 (1).jpeg", "IMG_2809.jpeg"]
```

Saving under an existing name replaces the collection; `theframe.delete_collection` removes one.

### Playlists in scripts

For one-off playlists, `play_files` also fits into scripts:

```yaml
script:
  the_frame_sunset_show:
    alias: "The Frame: Sunset show"
    sequence:
      - action: theframe.play_files
        data:
          file_names:
            - sunset_01.jpg
            - sunset_02.jpg
            - harbor_evening.jpg
      - action: switch.turn_on
        target:
          entity_id: switch.the_frame_slideshow
```

| `play_files` field | Default | Meaning |
| --- | --- | --- |
| `file_names` | required | File names as in the image folder, in order. Files not on the TV are skipped with a warning in the log. |
| `slideshow_index` | `0` | Position to start at (0-based) |
| `start` | `true` | Show that image at once; otherwise wait for the next timer step |

## Media browser

**Media → The Frame** lists all images, or the images per keyword, with thumbnails. To show one on the TV, pick **The Frame Player** as the target: the Frame's Art Mode is not a DLNA renderer, so other players would show the image outside Art Mode. Thumbnails are served through Home Assistant and work remotely too.

## Configuration

- **Hide keywords:** **Settings → Devices & Services → The Frame → Configure**, enter keywords to hide (e.g. `TheFrame, exported`). Their switches and media browser folders disappear, and the collections editor no longer offers them; the add-on's data is unchanged.
- **Change the add-on URL:** **⋮ → Reconfigure** on the integration; entities and history are kept.
- **Apple Home:** expose `select.the_frame_collection`, `switch.the_frame_slideshow`, `select.the_frame_slideshow_interval` and the next/previous buttons in the HomeKit bridge. Apple Home shows each select as one tile. Leave the keyword switches out and put the combinations you want into collections instead.
- **New collections in Apple Home:** new, renamed and deleted collections normally show up in the Apple Home tile on their own (checked with HAOS and the HomeKit bridge, November 2026). If they don't in your setup, turn on **Configure → Reload the HomeKit bridge when collections change**: every bridge that shows `select.the_frame_collection` then reloads 30 seconds after the last change (one reload per editing session); Apple Home is unresponsive for a few seconds during the reload.

**Image label:** title, place and capture date of the current image, e.g. in a Markdown card next to the live image (place names need the add-on option `place_names`):

```yaml
type: markdown
content: >
  {% set s = 'sensor.the_frame_current_image' %}
  **{{ state_attr(s, 'title') or state_attr(s, 'description') or state_attr(s, 'file_name') }}**<br>
  {{ state_attr(s, 'place') or '' }}
  {% if state_attr(s, 'taken') %} · {{ as_datetime(state_attr(s, 'taken')).strftime('%B %Y') }}{% endif %}
```

A starter dashboard is in [`dashboards/theframe.yaml`](dashboards/theframe.yaml); its header explains how to add it. Replace the keyword switches with your own.

**Images from OneDrive:** the add-on syncs a local folder with the TV. To fill that folder from OneDrive or another cloud, see *Images from OneDrive* in [DOCS.md](theframe_controller/DOCS.md).

**Coming from the old YAML setup** (helpers, template switches, `rest_command`s and automations from add-on versions before 1.3): the integration replaces all of it. Since 1.4.0 the add-on only serves `/api/v1`, so old `rest_command`s calling `/sync_files`, `/initialize_slideshow` and similar no longer work; remove them.

## Development

```
custom_components/theframe/   integration
theframe_controller/          add-on (config.yaml, Dockerfile, app/theframe.py, DOCS.md)
tests/                        add-on, API client and contract tests, fake TV (fake_tv.py)
tests_ha/                     Home Assistant tests for the integration
tests_e2e/                    browser tests of the collections editor (Playwright)
docs/DESIGN.md                architecture and decisions
```

**Tests.** `tests/` runs with Python 3.11 and the add-on's requirements:

```bash
pip install -r theframe_controller/requirements.txt pytest pyyaml httpx ruff
ruff check . && pytest
```

`tests/fake_tv.py` stands in for the TV, with responses recorded from a real 2022 Frame. `tests/test_contract.py` checks every endpoint the integration calls against the add-on's OpenAPI document. The Home Assistant tests need Python 3.13:

```bash
pip install pytest-homeassistant-custom-component
python -m pytest tests_ha -o asyncio_mode=auto
```

The collections editor's browser tests need Playwright with Chromium and WebKit:

```bash
pip install pytest-playwright
python -m playwright install chromium webkit
python -m pytest tests_e2e --browser chromium --browser webkit
```

**CI** runs lint, all three test suites, hassfest, HACS validation, the add-on linter and image builds for aarch64 and amd64 on every pull request. `main` is protected: changes go through pull requests with passing checks.

**Releases.** Set the same version in `theframe_controller/config.yaml` and `custom_components/theframe/manifest.json`, add a line to `theframe_controller/CHANGELOG.md`, merge, then push a tag `vX.Y.Z`. The release workflow checks the versions, publishes the add-on images to `ghcr.io/exploramus/theframe-controller-{arch}` and creates the GitHub release for HACS. Release tags cannot be moved or deleted.

## License

GPL-3.0, see [LICENSE](LICENSE). The add-on uses [samsungframetv](https://pypi.org/project/samsungframetv/) (LGPL-3.0).
