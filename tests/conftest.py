from datetime import UTC, datetime

import pytest

from goldsignals.db import connect

T0 = datetime(2026, 11, 30, 8, 0, tzinfo=UTC)


@pytest.fixture
def conn():
    c = connect(":memory:")
    yield c
    c.close()
