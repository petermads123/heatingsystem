"""Remembers how far open a source has been in the latest hours."""

from collections import deque
from typing import Any

from heatingsystem._validation import between


class LookBack:
    """How far open a source has been within its window.

    Only the time that is recorded counts, so a pause leaves everything where it was.
    """

    def __init__(self, hours: float) -> None:
        """Create an empty look-back.

        Args:
            hours: The length of the window. 0 remembers nothing.

        Raises:
            ValueError: If ``hours`` is below 0.
        """
        self.hours = between("hours", hours, 0.0)
        self._parts: deque[tuple[float, float]] = deque()

    def record(self, hours: float, open_hours: float) -> None:
        """Add the latest time.

        Args:
            hours: How long it was.
            open_hours: What it adds up to in hours of fully open.

        Raises:
            ValueError: If ``hours`` is negative or ``open_hours`` is more than ``hours``.
        """
        length = between("hours", hours, 0.0)
        opened = between("open_hours", open_hours, 0.0, length + 1e-9)
        if length > 0:
            self._parts.append((length, min(opened, length)))
        self.resize(self.hours)

    def resize(self, hours: float) -> None:
        """Change the length of the window and drop what falls outside it.

        Args:
            hours: The new length.

        Raises:
            ValueError: If ``hours`` is below 0.
        """
        self.hours = between("hours", hours, 0.0)
        surplus = self.covered - self.hours
        while surplus > 1e-9:
            length, opened = self._parts.popleft()
            if length > surplus:
                left = length - surplus
                self._parts.appendleft((left, opened * left / length))
            surplus -= length

    @property
    def covered(self) -> float:
        """The hours that are remembered, at most the length of the window."""
        return sum(length for length, _ in self._parts)

    @property
    def share(self) -> float | None:
        """How far open the source has been on average, None when nothing is remembered."""
        covered = self.covered
        if covered <= 0:
            return None
        return sum(opened for _, opened in self._parts) / covered

    def to_dict(self) -> dict[str, Any]:
        """Return the look-back as JSON-ready data.

        Returns:
            The data `restore` takes.
        """
        return {"parts": [[length, opened] for length, opened in self._parts]}

    def restore(self, data: dict[str, Any]) -> None:
        """Take over a stored look-back.

        Args:
            data: What `to_dict` returned.

        Raises:
            ValueError: If a stored part is not valid.
        """
        self._parts.clear()
        for length, opened in data["parts"]:
            self.record(length, opened)


def main() -> None:
    """Showcase a relay that was on for two of its latest four hours."""
    look = LookBack(hours=4.0)
    history = [(3.0, 0.0), (2.0, 2.0), (1.0, 0.0)]

    for hours, open_hours in history:
        look.record(hours, open_hours)

    print(f"{look.covered:.0f} hours remembered, open {look.share:.0%} of them")


if __name__ == "__main__":
    main()
