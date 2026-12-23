"""The PI controller of one room."""

from typing import Any

from heatingsystem._validation import between, clamp, finite


class PIController:
    """Turns a temperature error into a wish for heat from 0 to 1.

    The wish is ``kp * error + i_term``. The integral term is kept in the unit of the wish
    and grows with ``ki`` per °C per hour, so neither a new gain nor another time between the
    steps makes it jump. It stands still while the wish is at 0 or 1 and the error pushes
    further out (anti-windup).

    Attributes:
        kp: Proportional gain per °C.
        ki: Integral gain per °C per hour.
        i_term: The integral term, from 0 to 1.
        p_term: The proportional term of the latest step, or None before the first.
    """

    def __init__(self, kp: float, ki: float, i_term: float = 0.0) -> None:
        """Create a controller.

        Args:
            kp: Proportional gain per °C.
            ki: Integral gain per °C per hour.
            i_term: The integral term to start from.

        Raises:
            ValueError: If a gain is negative or ``i_term`` is outside 0 to 1.
        """
        self.kp = between("kp", kp, 0.0)
        self.ki = between("ki", ki, 0.0)
        self.i_term = between("i_term", i_term, 0.0, 1.0)
        self.p_term: float | None = None

    def update(self, error: float, hours: float, rate: float = 1.0) -> float:
        """Take one step.

        Args:
            error: The setpoint minus the temperature, in °C.
            hours: The time since the step before. 0 gives the wish without moving the
                integral term.
            rate: The speed of the integral term, where 1 is normal and 0 stands still.

        Returns:
            The wish for heat, from 0 to 1.

        Raises:
            ValueError: If a value is not finite, or ``hours`` or ``rate`` is negative.
        """
        error = finite("error", error)
        change = (
            self.ki * error * between("hours", hours, 0.0) * between("rate", rate, 0.0)
        )
        self.p_term = self.kp * error
        moved = self.p_term + self.i_term + change
        if not (moved > 1.0 and change > 0) and not (moved < 0.0 and change < 0):
            self.i_term = clamp(self.i_term + change)
        return clamp(self.p_term + self.i_term)

    def reset(self) -> None:
        """Start the integral term over from 0."""
        self.i_term = 0.0

    def to_dict(self) -> dict[str, Any]:
        """Return the state as JSON-ready data; the gains belong to the house.

        Returns:
            The data `restore` takes.
        """
        return {"i_term": self.i_term}

    def restore(self, data: dict[str, Any]) -> None:
        """Take over a stored state.

        Args:
            data: What `to_dict` returned.

        Raises:
            ValueError: If the stored integral term is outside 0 to 1.
        """
        self.i_term = between("i_term", data["i_term"], 0.0, 1.0)


def main() -> None:
    """Showcase a cold room that is warming up."""
    controller = PIController(kp=0.2, ki=0.005)
    errors = [2.0, 1.0, 0.5, 0.0]
    hours = 6.0

    wishes = [controller.update(error, hours) for error in errors]

    for error, wish in zip(errors, wishes, strict=True):
        print(f"{error:.1f} °C too cold: wishes {wish:.1%}")
    print(f"integral term afterwards: {controller.i_term:.1%}")


if __name__ == "__main__":
    main()
