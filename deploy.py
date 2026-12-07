"""Fail-closed marker for the retired legacy deployment entrypoint."""

from __future__ import annotations

from collections.abc import Sequence
import sys


RETIRED_MESSAGE = (
    "Legacy deployment is retired. This checkout must not deploy current "
    "SMC code; use the verified live-ops procedure."
)


def main(argv: Sequence[str] | None = None) -> int:
    """Explain the retirement and reject every attempted invocation."""
    del argv
    print(RETIRED_MESSAGE, file=sys.stderr)
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
