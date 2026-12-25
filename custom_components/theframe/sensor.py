"""Sensor platform for The Frame."""

from __future__ import annotations

from homeassistant.components.sensor import SensorDeviceClass, SensorEntity, SensorStateClass
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import UnitOfInformation
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .const import DATA_FILES, DATA_STATUS, DOMAIN, IMAGE_META_FIELDS
from .coordinator import TheFrameCoordinator
from .entity import TheFrameEntity


async def async_setup_entry(
    hass: HomeAssistant, entry: ConfigEntry, async_add_entities: AddEntitiesCallback
) -> None:
    coordinator: TheFrameCoordinator = hass.data[DOMAIN][entry.entry_id]["coordinator"]
    async_add_entities(
        [
            CurrentImageSensor(coordinator),
            ImageCountSensor(coordinator),
            SlideshowIndexSensor(coordinator),
            SyncSensor(coordinator),
        ]
    )

    # only TVs with art API 6.0 tell their free storage, and only once they are on
    added = False

    @callback
    def add_storage_sensor() -> None:
        nonlocal added
        if not added and coordinator.status.get("photo_storage"):
            added = True
            async_add_entities([PhotoStorageSensor(coordinator)])

    add_storage_sensor()
    entry.async_on_unload(coordinator.async_add_listener(add_storage_sensor))


class CurrentImageSensor(TheFrameEntity, SensorEntity):
    """Content ID of the image currently shown on the TV."""

    _attr_name = "Current Image"
    _attr_icon = "mdi:image"

    def __init__(self, coordinator: TheFrameCoordinator) -> None:
        super().__init__(coordinator)
        self._attr_unique_id = f"{coordinator.entry.entry_id}_current_image"

    @property
    def native_value(self) -> str | None:
        status = (self.coordinator.data or {}).get(DATA_STATUS) or {}
        return status.get("current_content_id")

    @property
    def extra_state_attributes(self) -> dict:
        status = (self.coordinator.data or {}).get(DATA_STATUS) or {}
        files = (self.coordinator.data or {}).get(DATA_FILES) or []
        cid = status.get("current_content_id")
        if not cid:
            return {}
        match = next((f for f in files if f.get("content_id") == cid), None)
        if not match:
            return {"content_id": cid}
        attributes = {
            "content_id": cid,
            "file_name": match.get("file_name"),
            "keywords": match.get("keywords", []),
        }
        # title, description, taken, place, latitude, longitude when the image has them
        attributes.update({key: match[key] for key in IMAGE_META_FIELDS if match.get(key) not in (None, "")})
        return attributes


class ImageCountSensor(TheFrameEntity, SensorEntity):
    """Number of images known to the add-on."""

    _attr_name = "Image Count"
    _attr_icon = "mdi:image-multiple"
    _attr_state_class = SensorStateClass.MEASUREMENT
    _attr_native_unit_of_measurement = "images"

    def __init__(self, coordinator: TheFrameCoordinator) -> None:
        super().__init__(coordinator)
        self._attr_unique_id = f"{coordinator.entry.entry_id}_image_count"

    @property
    def native_value(self) -> int | None:
        status = (self.coordinator.data or {}).get(DATA_STATUS) or {}
        return status.get("file_count")


class SlideshowIndexSensor(TheFrameEntity, SensorEntity):
    """Current position inside the running slideshow."""

    _attr_name = "Slideshow Position"
    _attr_icon = "mdi:counter"
    _attr_entity_registry_enabled_default = False

    def __init__(self, coordinator: TheFrameCoordinator) -> None:
        super().__init__(coordinator)
        self._attr_unique_id = f"{coordinator.entry.entry_id}_slideshow_index"

    @property
    def native_value(self) -> int | None:
        position = self.coordinator.slideshow.get("position")
        return None if position is None or position < 0 else position

    @property
    def extra_state_attributes(self) -> dict:
        slideshow = self.coordinator.slideshow
        return {
            "slideshow_count": slideshow.get("count"),
            "mode": slideshow.get("mode"),
            "current_file": self.coordinator.status.get("current_file"),
        }


class SyncSensor(TheFrameEntity, SensorEntity):
    """State of the add-on's sync job: idle, queued (waiting for art mode), running or done."""

    _attr_name = "Sync"
    _attr_icon = "mdi:cloud-sync"

    def __init__(self, coordinator: TheFrameCoordinator) -> None:
        super().__init__(coordinator)
        self._attr_unique_id = f"{coordinator.entry.entry_id}_sync_job"

    @property
    def native_value(self) -> str:
        job = self.coordinator.status.get("job") or {}
        return job.get("state", "idle")

    @property
    def extra_state_attributes(self) -> dict:
        job = self.coordinator.status.get("job") or {}
        return {k: job.get(k) for k in ("total", "done", "attempts", "error", "warning", "started", "finished")}


class PhotoStorageSensor(TheFrameEntity, SensorEntity):
    """Storage the TV has left for uploaded photos."""

    _attr_name = "Free Photo Storage"
    _attr_icon = "mdi:harddisk"
    _attr_device_class = SensorDeviceClass.DATA_SIZE
    _attr_state_class = SensorStateClass.MEASUREMENT
    _attr_native_unit_of_measurement = UnitOfInformation.BYTES
    _attr_suggested_unit_of_measurement = UnitOfInformation.MEGABYTES
    _attr_suggested_display_precision = 0

    def __init__(self, coordinator: TheFrameCoordinator) -> None:
        super().__init__(coordinator)
        self._attr_unique_id = f"{coordinator.entry.entry_id}_photo_storage"

    @property
    def native_value(self) -> int | None:
        return (self.coordinator.status.get("photo_storage") or {}).get("free")

    @property
    def extra_state_attributes(self) -> dict:
        storage = self.coordinator.status.get("photo_storage") or {}
        return {"system_storage_low": storage.get("system_low")}
