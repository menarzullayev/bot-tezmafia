from __future__ import annotations

import asyncio

from tezmafia.runtime.app import run


def main() -> None:
    asyncio.run(run())


if __name__ == "__main__":  # pragma: no cover
    main()
