"""Status sensor tests, with Home Assistant stubbed out (it is not installed)."""

from __future__ import annotations

import asyncio
import importlib
import sys
from types import ModuleType, SimpleNamespace
from unittest.mock import MagicMock

import pytest

ADDRESS = "AA:BB:CC:DD:EE:FF"


class _Entity:
    _attr_is_on = None

    def async_on_remove(self, func):
        pass


@pytest.fixture
def env(monkeypatch):
    """Import binary_sensor against stubs; ``now``/``info`` drive the clock/cache."""
    state = SimpleNamespace(now=10_000.0, info=None)

    for name in (
        "homeassistant",
        "homeassistant.components",
        "homeassistant.components.bluetooth",
        "homeassistant.components.binary_sensor",
        "homeassistant.const",
        "homeassistant.core",
        "homeassistant.helpers",
        "homeassistant.helpers.device_registry",
        "homeassistant.helpers.entity_platform",
        "homeassistant.helpers.event",
    ):
        module = ModuleType(name)
        module.__getattr__ = lambda attr: MagicMock()
        monkeypatch.setitem(sys.modules, name, module)

    bluetooth = sys.modules["homeassistant.components.bluetooth"]
    bluetooth.MONOTONIC_TIME = lambda: state.now
    bluetooth.async_last_service_info = lambda *a, **k: state.info
    sys.modules["homeassistant.components"].bluetooth = bluetooth
    sys.modules["homeassistant.components.binary_sensor"].BinarySensorEntity = _Entity
    sys.modules["homeassistant.const"].CONF_ADDRESS = "address"
    sys.modules["homeassistant.core"].callback = lambda func: func

    monkeypatch.setattr(
        sys.modules["halo_lite"], "HaloConfigEntry", object, raising=False
    )
    monkeypatch.delitem(sys.modules, "halo_lite.binary_sensor", raising=False)
    module = importlib.import_module("halo_lite.binary_sensor")

    sensor = module.HaloAdvertisingBinarySensor(
        SimpleNamespace(data={"address": ADDRESS}, title="HPUMP")
    )
    sensor.hass = None
    sensor.async_write_ha_state = MagicMock()
    state.sensor = sensor
    state.off_after = module.OFF_AFTER.total_seconds()
    yield state
    sys.modules.pop("halo_lite.binary_sensor", None)


def _heard(env):
    env.info = SimpleNamespace(time=env.now)
    return env.info


def test_identical_repeats_keep_it_on(env):
    # Only the first advertisement reaches the callback; HA just refreshes the
    # cached time for identical repeats.
    env.sensor._advertisement_seen(_heard(env), None)
    for _ in range(100):
        env.now += 30
        _heard(env)
        env.sensor._check_stale(None)
        assert env.sensor._attr_is_on is True
    env.sensor.async_write_ha_state.assert_called_once()


def test_off_after_silence_then_back_on(env):
    env.sensor._advertisement_seen(_heard(env), None)
    env.now += env.off_after
    env.sensor._check_stale(None)
    assert env.sensor._attr_is_on is True
    env.now += 1
    env.sensor._check_stale(None)
    assert env.sensor._attr_is_on is False
    env.sensor._advertisement_seen(_heard(env), None)
    assert env.sensor._attr_is_on is True


def test_history_expiry_does_not_drop_a_recent_sighting(env):
    env.sensor._advertisement_seen(_heard(env), None)
    env.info = None
    env.now += 60
    env.sensor._check_stale(None)
    assert env.sensor._attr_is_on is True


@pytest.mark.parametrize(("age", "expected"), [(3600, False), (10, True), (None, False)])
def test_startup_uses_the_real_age_of_the_cache(env, age, expected):
    env.info = None if age is None else SimpleNamespace(time=env.now - age)
    asyncio.run(env.sensor.async_added_to_hass())
    assert env.sensor._attr_is_on is expected
