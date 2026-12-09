"""Mark every test that uses a database fixture as `db` (decision 0008.102).

Copy this file to tests/db_marker.py, then import the hooks in tests/conftest.py:

    from db_marker import pytest_addoption, pytest_collection_modifyitems, pytest_configure

and name the database fixtures in pyproject.toml:

    [tool.pytest.ini_options]
    db_fixtures = ["db_session", "db_engine"]

A test that requests one of them, directly or through another fixture, gets the `db`
marker, so no test needs a hand-written mark. The CI input `db-matrix-marker` runs
`-m db` on the PostgreSQL and MySQL legs; the SQLite leg runs the whole suite.
`db` is registered here, so `--strict-markers` accepts it.
"""

from collections.abc import Iterable

import pytest


def pytest_addoption(parser: pytest.Parser) -> None:
    parser.addini("db_fixtures", type="args", default=[], help="fixtures that need a database")


def pytest_configure(config: pytest.Config) -> None:
    config.addinivalue_line("markers", "db: needs a real database server (0008.102)")


def pytest_collection_modifyitems(config: pytest.Config, items: list[pytest.Item]) -> None:
    names = set(config.getini("db_fixtures"))
    if not names:
        return
    for item in items:
        requested: Iterable[str] = getattr(item, "fixturenames", ())
        if names.intersection(requested):
            item.add_marker(pytest.mark.db)
