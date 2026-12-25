"""Shows sync problems the user has to solve under Settings > Repairs."""

from __future__ import annotations

from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import issue_registry as ir

from .const import DOMAIN
from .coordinator import TheFrameCoordinator

# the TV's art error codes that no retry solves; others (dropped connection, busy TV) usually pass
NEEDS_USER = {"insufficient_space", "insufficient_system_space", "no_permission", "sso_required"}


class SyncIssue:
    """Creates one repair issue while a sync cannot finish, and removes it once a sync works again."""

    def __init__(self, hass: HomeAssistant, coordinator: TheFrameCoordinator) -> None:
        self.hass = hass
        self.coordinator = coordinator
        self.issue_id = f"sync_problem_{coordinator.entry.entry_id}"

    def start(self):
        self.update()
        remove_listener = self.coordinator.async_add_listener(self.update)

        @callback
        def stop() -> None:
            remove_listener()
            ir.async_delete_issue(self.hass, DOMAIN, self.issue_id)

        return stop

    @callback
    def update(self) -> None:
        job = self.coordinator.status.get("job") or {}
        if job.get("state") == "running" and not job.get("warning"):
            return  # a retry in progress; its result decides
        message = job.get("error") if job.get("error_code") in NEEDS_USER else job.get("warning")
        if not message:
            ir.async_delete_issue(self.hass, DOMAIN, self.issue_id)
            return
        ir.async_create_issue(
            self.hass,
            DOMAIN,
            self.issue_id,
            is_fixable=False,
            severity=ir.IssueSeverity.WARNING,
            translation_key="sync_problem",
            translation_placeholders={"message": message},
        )
