import sys
import sysconfig
import typing

import pytest
from modern_di import Container
from taskiq import InMemoryBroker

from modern_di_taskiq import setup_di
from tests.dependencies import Dependencies


@pytest.fixture
def broker() -> InMemoryBroker:
    broker_ = InMemoryBroker()
    setup_di(broker_, container=Container(groups=[Dependencies]))
    return broker_


@pytest.fixture(scope="session", autouse=True)
def _check_gil_after_tests() -> typing.Iterator[None]:
    yield
    assert (
        sys.version_info < (3, 13) or not sysconfig.get_config_var("Py_GIL_DISABLED") or not sys._is_gil_enabled()  # noqa: SLF001
    ), "GIL was enabled during the test session"
