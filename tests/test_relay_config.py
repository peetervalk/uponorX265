"""Controller relays (`C?_controller_relays_config`).

One number says what both relays of a controller are used for, and what it
means depends on the controller: on a sub-controller 1 is "not in use" only
while pump control is common and the system cannot cool. It used to be called
that everywhere, so picking "Not in use" for the main controller really
configured its second relay as a heating/cooling switch.

The names and the choices per controller are those of Uponor's own app.
"""

import json
from pathlib import Path
from unittest.mock import AsyncMock, patch

import pytest
from homeassistant.const import CONF_HOST
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers import entity_registry as er

from custom_components.uponorx265.const import CONF_INSTALLER_SETTINGS, DOMAIN
from tests.helpers import MockConfigEntry, make_state_proxy

UNIQUE_ID = "uponorx265_test"
COMPONENT = Path(__file__).parent.parent / "custom_components" / "uponorx265"


def _system(cooling=False, common_pump=False, **relays):
    return {
        "sys_cooling_available": "1" if cooling else "0",
        "sys_pump_management": "1" if common_pump else "0",
        **{f"{controller}_controller_relays_config": raw for controller, raw in relays.items()},
    }


@pytest.mark.parametrize(
    ("raw", "name"),
    [
        ("0", "pump_dehumidifier"),
        ("1", "pump_heat_cool"),
        ("2", "chiller_heater"),
        ("3", "pump_heater"),
        ("4", "pump_eco_comfort"),
        ("7", "not_configured"),
        ("5", None),
    ],
)
@pytest.mark.parametrize("common_pump", [True, False])
@pytest.mark.parametrize("cooling", [True, False])
async def test_main_controller_names_do_not_depend_on_the_system(hass, raw, name, cooling, common_pump):
    proxy = make_state_proxy(hass, data=_system(cooling, common_pump, C1=raw))

    assert proxy.get_controller_relayconfig("C1") == name


@pytest.mark.parametrize(
    ("cooling", "common_pump", "zero", "one"),
    [
        (False, False, "pump_dehumidifier", "pump_only"),
        (False, True, "dehumidifier", "not_in_use"),
        (True, False, "pump_dehumidifier", "pump_heat_cool"),
        (True, True, "dehumidifier", "heat_cool"),
    ],
)
async def test_sub_controller_names_follow_pump_control_and_cooling(hass, cooling, common_pump, zero, one):
    proxy = make_state_proxy(hass, data=_system(cooling, common_pump, C2="0", C3="1"))

    assert proxy.get_controller_relayconfig("C2") == zero
    assert proxy.get_controller_relayconfig("C3") == one


async def test_no_answer_yet_is_none(hass):
    assert make_state_proxy(hass).get_controller_relayconfig("C1") is None


async def test_choices_are_the_ones_the_app_offers(hass):
    heating = make_state_proxy(hass, data=_system())
    assert heating.get_relay_config_choices("C1") == ["pump_heater", "pump_eco_comfort", "not_configured"]
    assert heating.get_relay_config_choices("C2") == ["pump_only", "not_configured"]

    cooling = make_state_proxy(hass, data=_system(cooling=True), unique_id="uponorx265_cooling")
    assert cooling.get_relay_config_choices("C1") == [
        "pump_dehumidifier", "pump_heat_cool", "chiller_heater",
        "pump_heater", "pump_eco_comfort", "not_configured",
    ]
    assert cooling.get_relay_config_choices("C2") == [
        "pump_dehumidifier", "pump_heat_cool", "not_configured",
    ]


@pytest.mark.parametrize("filename", ["strings.json", "translations/en.json", "translations/sv.json"])
async def test_every_name_is_translated(hass, filename):
    names = set()
    for cooling in (True, False):
        for common_pump in (True, False):
            proxy = make_state_proxy(
                hass, data=_system(cooling, common_pump), unique_id=f"{cooling}{common_pump}"
            )
            for controller in ("C1", "C2"):
                names |= set(proxy.get_relay_config_names(controller).values())

    entity = json.loads((COMPONENT / filename).read_text(encoding="utf-8"))["entity"]
    assert set(entity["select"]["relay_config"]["state"]) == names
    assert set(entity["sensor"]["relay_config"]["state"]) == names


async def _setup_select(hass, data):
    """Set up installer mode for real; returns the client and the C1/C2 selects."""
    config = {CONF_HOST: "192.168.1.10", "name": "Uponor", CONF_INSTALLER_SETTINGS: True}
    entry = MockConfigEntry(domain=DOMAIN, data=config, options=config, unique_id=UNIQUE_ID)
    entry.add_to_hass(hass)

    client = AsyncMock()
    client.get_data.return_value = {
        "sys_controller_1_presence": "1",
        "controller1_id": "419000001",
        "C1_thermostat_1_presence": "1",
        "C1_thermostat1_id": "286000001",
        "sys_controller_2_presence": "1",
        "controller2_id": "419000002",
        "C2_thermostat_1_presence": "1",
        "C2_thermostat1_id": "286000002",
        **data,
    }
    client.get_device_info.return_value = {}
    with (
        patch("custom_components.uponorx265.UponorJnap", return_value=client),
        patch("custom_components.uponorx265.async_track_time_interval", return_value=lambda: None),
    ):
        assert await hass.config_entries.async_setup(entry.entry_id) is True
        await hass.async_block_till_done()

    reg = er.async_get(hass)
    return client, *(
        reg.async_get_entity_id("select", DOMAIN, f"{UNIQUE_ID}_{controller_id}_relay_config")
        for controller_id in ("419000001", "419000002")
    )


async def _select(hass, entity_id, option):
    await hass.services.async_call(
        "select", "select_option", {"entity_id": entity_id, "option": option}, blocking=True
    )


async def test_not_in_use_can_no_longer_turn_the_main_controller_into_a_heat_cool_switch(hass):
    client, main, _ = await _setup_select(hass, _system(common_pump=True, C1="3", C2="1"))

    with pytest.raises(ServiceValidationError):
        await _select(hass, main, "not_in_use")

    client.send_data.assert_not_awaited()


async def test_selecting_an_option_writes_its_value(hass):
    client, main, sub = await _setup_select(hass, _system(cooling=True, C1="3", C2="7"))

    await _select(hass, main, "chiller_heater")
    client.send_data.assert_awaited_with({"C1_controller_relays_config": "2"})
    assert hass.states.get(main).state == "chiller_heater"

    await _select(hass, sub, "pump_heat_cool")
    client.send_data.assert_awaited_with({"C2_controller_relays_config": "1"})
    assert hass.states.get(sub).state == "pump_heat_cool"


async def test_a_value_that_is_not_on_offer_is_still_shown(hass):
    """Earlier versions could write one, such as 3 to a sub-controller."""
    _, main, sub = await _setup_select(hass, _system(common_pump=True, C1="1", C2="3"))

    assert hass.states.get(main).state == "pump_heat_cool"
    assert hass.states.get(sub).state == "pump_heater"
    assert hass.states.get(sub).attributes["options"] == ["not_in_use", "not_configured", "pump_heater"]
