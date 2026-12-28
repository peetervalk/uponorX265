"""A target temperature reads back as what was set.

The gateway counts in tenths of a degree Fahrenheit, so most tenths of a degree
Celsius fall between two steps. Writing used to cut the remainder off and
reading cut it off again, which showed every target other than a whole or half
degree 0.1 too low: 24.1 came back as 24.0.
"""

import pytest

from tests.helpers import make_state_proxy, thermostat_data

THERMOSTAT = "C1_T1"
TENTHS = [tenth / 10 for tenth in range(51, 350)]


def _proxy(hass, **data):
    # Limits well outside the tested range: a setpoint sitting exactly on one is
    # shown without the ECO and cooling offsets, which is not what is tested here.
    return make_state_proxy(
        hass, data={**thermostat_data(THERMOSTAT, 20.0, min_c=0.0, max_c=40.0), **data}
    )


@pytest.mark.parametrize(
    "mode",
    [
        {"sys_heat_cool_mode": "0"},
        {"sys_heat_cool_mode": "1", "sys_heat_cool_offset": "36"},
    ],
    ids=["heating", "cooling"],
)
async def test_every_tenth_of_a_degree_reads_back(hass, mode):
    proxy = _proxy(hass, **mode)

    for temp in TENTHS:
        await proxy.async_set_target_temperature(THERMOSTAT, temp)
        assert proxy.get_setpoint(THERMOSTAT) == temp


async def test_the_nearest_step_is_written(hass):
    proxy = _proxy(hass)

    await proxy.async_set_target_temperature(THERMOSTAT, 20.6)  # 690.8

    proxy._client.send_data.assert_awaited_once_with({f"{THERMOSTAT}_setpoint": 691})


async def test_whole_fahrenheit_degrees_are_stored_exactly(hass):
    """Home Assistant converts the target to Celsius before handing it over."""
    proxy = _proxy(hass)

    for fahrenheit in range(42, 95):
        await proxy.async_set_target_temperature(THERMOSTAT, (fahrenheit - 32) * 5 / 9)
        assert proxy._data[f"{THERMOSTAT}_setpoint"] == fahrenheit * 10


async def test_a_target_written_by_an_earlier_version_reads_right_too(hass):
    """24.1 was stored as 753 rather than 754, which is still closest to 24.1."""
    assert _proxy(hass, **{f"{THERMOSTAT}_setpoint": "753"}).get_setpoint(THERMOSTAT) == 24.1
