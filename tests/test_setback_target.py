"""Setting a target temperature while ECO or Away is active.

The room's ECO setback is changed, in steps of half a degree, and its comfort
setpoint left alone. The setback cannot be negative, so there is no way to reach
a target beyond comfort. That used to be cut off at a setback of 0, which gave
the room its comfort temperature instead of the requested one and lost the
setback for every later ECO period, without saying so. It is refused with an
explanation instead. Comfort itself can be set: that is a setback of 0.
"""

import json
from pathlib import Path

import pytest
from homeassistant.const import ATTR_TEMPERATURE
from homeassistant.exceptions import ServiceValidationError
from homeassistant.util.unit_system import US_CUSTOMARY_SYSTEM

from custom_components.uponorx265.climate import UponorClimate
from tests.helpers import make_state_proxy, thermostat_data

COMPONENT = Path(__file__).parent.parent / "custom_components" / "uponorx265"
THERMOSTAT = "C1_T1"
SETBACK = f"{THERMOSTAT}_eco_offset"

AWAY = {"sys_forced_eco_mode": "1"}
ECO_PROFILE = {f"{THERMOSTAT}_stat_cb_comfort_eco_mode": "1"}


def _proxy(hass, active, **data):
    """Comfort 20 C with a 4 C setback, heating unless told otherwise."""
    return make_state_proxy(
        hass,
        data={
            **thermostat_data(THERMOSTAT, 20.0, min_c=5.0, max_c=35.0),
            SETBACK: "72",
            "sys_heat_cool_mode": "0",
            f"cust_{THERMOSTAT}_name": "Kitchen",
            **active,
            **data,
        },
    )


@pytest.mark.parametrize("active", [AWAY, ECO_PROFILE], ids=["away", "eco_profile"])
async def test_a_target_below_comfort_changes_the_setback(hass, active):
    proxy = _proxy(hass, active)
    assert proxy.get_setpoint(THERMOSTAT) == 16.0

    await proxy.async_set_target_temperature(THERMOSTAT, 18.5)

    proxy._client.send_data.assert_awaited_once_with({SETBACK: 27})
    assert proxy.get_setpoint(THERMOSTAT) == 18.5


async def test_every_half_degree_is_reachable(hass):
    proxy = _proxy(hass, AWAY)

    for halves in range(11, 40):  # 5.5 to 19.5
        await proxy.async_set_target_temperature(THERMOSTAT, halves / 2)
        assert proxy._data[SETBACK] == (40 - halves) * 9
        assert proxy.get_setpoint(THERMOSTAT) == halves / 2


@pytest.mark.parametrize(
    ("target", "setback", "shown"),
    [(18.3, 27, 18.5), (18.2, 36, 18.0), (19.7, 9, 19.5)],
)
async def test_the_setback_goes_to_the_nearest_half_degree(hass, target, setback, shown):
    proxy = _proxy(hass, AWAY)

    await proxy.async_set_target_temperature(THERMOSTAT, target)

    proxy._client.send_data.assert_awaited_once_with({SETBACK: setback})
    assert proxy.get_setpoint(THERMOSTAT) == shown


async def test_half_a_degree_is_fahrenheit_for_fahrenheit_users(hass):
    """Comfort is 68 F. 63 F is a setback of 5 F, which is not a whole number of half Celsius degrees."""
    hass.config.units = US_CUSTOMARY_SYSTEM
    proxy = _proxy(hass, AWAY)

    await proxy.async_set_target_temperature(THERMOSTAT, (63 - 32) * 5 / 9)

    proxy._client.send_data.assert_awaited_once_with({SETBACK: 50})


@pytest.mark.parametrize("active", [AWAY, ECO_PROFILE], ids=["away", "eco_profile"])
async def test_a_target_above_comfort_is_refused_and_keeps_the_setback(hass, active):
    proxy = _proxy(hass, active)

    with pytest.raises(ServiceValidationError) as raised:
        await proxy.async_set_target_temperature(THERMOSTAT, 21)

    assert raised.value.translation_key == "target_above_comfort"
    assert raised.value.translation_placeholders == {"room_name": "Kitchen", "comfort": "20.0 °C"}
    proxy._client.send_data.assert_not_awaited()
    assert proxy.get_eco_setback(THERMOSTAT) == 4.0
    assert proxy.get_setpoint(THERMOSTAT) == 16.0


@pytest.mark.parametrize("active", [AWAY, ECO_PROFILE], ids=["away", "eco_profile"])
@pytest.mark.parametrize("target", [19.8, 20, 20.2])
async def test_comfort_itself_is_accepted(hass, active, target):
    """So is a target whose nearest half degree is comfort."""
    proxy = _proxy(hass, active)

    await proxy.async_set_target_temperature(THERMOSTAT, target)

    proxy._client.send_data.assert_awaited_once_with({SETBACK: 0})
    assert proxy.get_setpoint(THERMOSTAT) == 20.0


async def test_a_setback_of_0_can_be_raised_again_during_away(hass):
    proxy = _proxy(hass, AWAY, **{SETBACK: "0"})

    await proxy.async_set_target_temperature(THERMOSTAT, 19.5)

    proxy._client.send_data.assert_awaited_once_with({SETBACK: 9})
    assert proxy.get_setpoint(THERMOSTAT) == 19.5


@pytest.mark.parametrize("filename", ["strings.json", "translations/en.json", "translations/sv.json"])
@pytest.mark.parametrize("key", ["target_above_comfort", "target_below_comfort"])
async def test_the_refusal_has_a_message(hass, filename, key):
    message = json.loads((COMPONENT / filename).read_text(encoding="utf-8"))["exceptions"][key]["message"]

    text = message.format(room_name="Kitchen", comfort="20.0 °C")
    assert "Kitchen" in text and "20.0 °C" in text


async def test_cooling_is_the_other_way_round(hass):
    """Comfort is 22 C here: the 20 C setpoint plus the system's 2 C cooling offset."""
    proxy = _proxy(hass, AWAY, sys_heat_cool_mode="1", sys_heat_cool_offset="36")
    assert proxy.get_setpoint(THERMOSTAT) == 26.0

    await proxy.async_set_target_temperature(THERMOSTAT, 25)
    proxy._client.send_data.assert_awaited_once_with({SETBACK: 54})
    assert proxy.get_setpoint(THERMOSTAT) == 25.0

    with pytest.raises(ServiceValidationError) as raised:
        await proxy.async_set_target_temperature(THERMOSTAT, 21)
    assert raised.value.translation_key == "target_below_comfort"
    assert raised.value.translation_placeholders["comfort"] == "22.0 °C"


async def test_the_message_uses_the_users_unit(hass):
    hass.config.units = US_CUSTOMARY_SYSTEM
    proxy = _proxy(hass, AWAY)

    with pytest.raises(ServiceValidationError) as raised:
        await proxy.async_set_target_temperature(THERMOSTAT, 21)

    assert raised.value.translation_placeholders["comfort"] == "68.0 °F"


async def test_without_eco_the_setpoint_is_written(hass):
    proxy = _proxy(hass, {})

    await proxy.async_set_target_temperature(THERMOSTAT, 21)

    proxy._client.send_data.assert_awaited_once_with({f"{THERMOSTAT}_setpoint": 698})


async def test_the_climate_entity_passes_the_refusal_on(hass):
    entity = UponorClimate("uponorx265_test", _proxy(hass, AWAY), THERMOSTAT)
    entity.hass = hass

    with pytest.raises(ServiceValidationError):
        await entity.async_set_temperature(**{ATTR_TEMPERATURE: 21})
