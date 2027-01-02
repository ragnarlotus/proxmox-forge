"""One application version observation, independent of its consumer."""

from dataclasses import dataclass

PENDING, CURRENT, UNKNOWN = 0, 1, 2


@dataclass(frozen=True)
class VersionObservation:
    status: int = UNKNOWN
    installed: str = "-"
    available: str = "-"

    @property
    def candidate(self):
        """A primary available version, not a component-only update."""
        if (self.status == PENDING and self.available != "-" and
                self.available.removeprefix("v") != self.installed.removeprefix("v")):
            return self.available
        return "-"
