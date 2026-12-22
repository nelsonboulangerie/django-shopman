"""Cada teste para os sensores da gaveta que os agentes dele criaram."""

import counter_agent
import pytest


@pytest.fixture(autouse=True)
def _para_os_sensores():
    yield
    for sensor in counter_agent._SENSORES:
        sensor.parar()
    counter_agent._SENSORES.clear()
