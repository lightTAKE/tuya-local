"""Tests for the light entity."""

from unittest.mock import AsyncMock, Mock

import pytest
from pytest_homeassistant.common import MockConfigEntry

from custom_components.tuya_local.const import (
    CONF_DEVICE_ID,
    CONF_PROTOCOL_VERSION,
    CONF_TYPE,
    DOMAIN,
)
from custom_components.tuya_local.helpers.device_config import TuyaEntityConfig
from custom_components.tuya_local.light import TuyaLocalLight, async_setup_entry


@pytest.mark.asyncio
async def test_init_entry(hass):
    """Test the initialisation."""
    entry = MockConfigEntry(
        domain=DOMAIN,
        data={
            CONF_TYPE: "goldair_gpph_heater",
            CONF_DEVICE_ID: "dummy",
            CONF_PROTOCOL_VERSION: "auto",
        },
    )
    # although async, the async_add_entities function passed to
    # async_setup_entry is called truly asynchronously. If we use
    # AsyncMock, it expects us to await the result.
    m_add_entities = Mock()
    m_device = AsyncMock()

    hass.data[DOMAIN] = {}
    hass.data[DOMAIN]["dummy"] = {}
    hass.data[DOMAIN]["dummy"]["device"] = m_device

    await async_setup_entry(hass, entry, m_add_entities)
    assert type(hass.data[DOMAIN]["dummy"]["light_display"]) is TuyaLocalLight
    m_add_entities.assert_called_once()


@pytest.mark.asyncio
async def test_init_entry_fails_if_device_has_no_light(hass):
    """Test initialisation when device has no matching entity"""
    entry = MockConfigEntry(
        domain=DOMAIN,
        data={
            CONF_TYPE: "smartplugv1",
            CONF_DEVICE_ID: "dummy",
            CONF_PROTOCOL_VERSION: "auto",
        },
    )
    # although async, the async_add_entities function passed to
    # async_setup_entry is called truly asynchronously. If we use
    # AsyncMock, it expects us to await the result.
    m_add_entities = Mock()
    m_device = AsyncMock()

    hass.data[DOMAIN] = {}
    hass.data[DOMAIN]["dummy"] = {}
    hass.data[DOMAIN]["dummy"]["device"] = m_device
    try:
        await async_setup_entry(hass, entry, m_add_entities)
        assert False
    except ValueError:
        pass
    m_add_entities.assert_not_called()


@pytest.mark.asyncio
async def test_init_entry_fails_if_config_is_missing(hass):
    """Test initialisation when device has no matching entity"""
    entry = MockConfigEntry(
        domain=DOMAIN,
        data={
            CONF_TYPE: "non_existing",
            CONF_DEVICE_ID: "dummy",
            CONF_PROTOCOL_VERSION: "auto",
        },
    )
    # although async, the async_add_entities function passed to
    # async_setup_entry is called truly asynchronously. If we use
    # AsyncMock, it expects us to await the result.
    m_add_entities = Mock()
    m_device = AsyncMock()

    hass.data[DOMAIN] = {}
    hass.data[DOMAIN]["dummy"] = {}
    hass.data[DOMAIN]["dummy"]["device"] = m_device
    try:
        await async_setup_entry(hass, entry, m_add_entities)
        assert False
    except ValueError:
        pass
    m_add_entities.assert_not_called()


@pytest.mark.asyncio
async def test_async_turn_on_with_white_param():
    """Test using WHITE param for async_turn_on."""
    mock_device = AsyncMock()
    mock_device.get_property = Mock()
    dps = {"1": True, "2": "colour", "3": 1000, "4": "ABCDEFFF"}
    mock_device.get_property.side_effect = lambda arg: dps[arg]
    mock_config = Mock()
    config = TuyaEntityConfig(
        mock_config,
        {
            "entity": "light",
            "dps": [
                {
                    "id": "1",
                    "name": "switch",
                    "type": "boolean",
                },
                {
                    "id": "2",
                    "name": "color_mode",
                    "type": "string",
                    "mapping": [
                        {
                            "dps_val": "white",
                            "value": "white",
                        },
                        {
                            "dps_val": "colour",
                            "value": "hs",
                        },
                    ],
                },
                {
                    "id": "3",
                    "name": "brightness",
                    "type": "integer",
                    "range": {
                        "min": 10,
                        "max": 1000,
                    },
                },
                {
                    "id": "4",
                    "name": "hs",
                    "type": "hex",
                },
            ],
        },
    )
    light = TuyaLocalLight(mock_device, config)
    await light.async_turn_on(white=128)
    mock_device.async_set_properties.assert_called_once_with({"2": "white", "3": 506})


@pytest.mark.asyncio
async def test_async_turn_on_with_brightness_on_packed_dp():
    """Switch-on must merge cleanly when the dp is shared across sub-fields.

    On packed dps where switch / brightness / color all share the same dp id
    (e.g. dp 51 with different masks), the switch-on branch was previously
    skipped once the brightness branch had populated `settings[dp_id]`,
    leaving the bulb with brightness staged but not actually on.

    For masked switch dps, the merge is always safe — `get_values_to_set`
    with `pending_map=settings` ORs onto the existing pending value — so the
    final write contains the switch byte AND the brightness bytes.
    """
    mock_device = AsyncMock()
    mock_device.get_property = Mock()
    # Bulb currently off: switch byte (mask 0001) is 0, brightness is 0.
    dps = {"1": "000000000000"}
    mock_device.get_property.side_effect = lambda arg: dps[arg]
    mock_config = Mock()
    config = TuyaEntityConfig(
        mock_config,
        {
            "entity": "light",
            "dps": [
                {
                    "id": "1",
                    "name": "switch",
                    "type": "hex",
                    "mask": "000100000000",
                },
                {
                    "id": "1",
                    "name": "brightness",
                    "type": "hex",
                    "mask": "0000FFFF0000",
                    "range": {"min": 0, "max": 1000},
                },
            ],
        },
    )
    light = TuyaLocalLight(mock_device, config)
    await light.async_turn_on(brightness=255)
    mock_device.async_set_properties.assert_called_once()
    sent = mock_device.async_set_properties.call_args[0][0]
    sent_value = int(sent["1"], 16)
    # brightness bytes set
    assert sent_value & 0x0000FFFF0000 != 0
    # switch byte also set (this is the bug — was zero before the fix)
    assert sent_value & 0x000100000000 != 0


@pytest.mark.parametrize(
    ("brightness_range", "ha_value", "expected_dps", "path"),
    [
        # brightness_to_value() uses scale_to_ranged_value((1,255), target, bright).
        # For small DP ranges, low HA brightness maps below the configured minimum:
        #   (1, 6), 20   -> 20 * 6/255       = 0.470   -> below min 1
        #   (10, 15), 20 -> 20 * 6/255 + 9    = 9.470   -> below min 10
        #   (1, 6), 1    -> 1  * 6/255        = 0.024   -> below min 1 (HA minimum)
        # Each case is tested via both code paths: brightness and white.
        # 1-4. Original bug: low brightness maps below min
        ({"min": 1, "max": 6}, 1, 1, "brightness"),
        ({"min": 1, "max": 6}, 1, 1, "white"),
        ({"min": 1, "max": 6}, 20, 1, "brightness"),
        ({"min": 1, "max": 6}, 20, 1, "white"),
        # 5-6 Theoretical case for a light that uses 0 as a non-off brightness value.
        ({"min": 0, "max": 6}, 1, 0, "brightness"),
        ({"min": 0, "max": 6}, 1, 0, "white"),
        # 7-8. Generic min: not just tied to min=1
        ({"min": 10, "max": 15}, 20, 10, "brightness"),
        ({"min": 10, "max": 15}, 20, 10, "white"),
        # 9-10. Wide range snap: ensures bright=1 snaps to physical min, not proportional (3.92 -> 4)
        ({"min": 1, "max": 1000}, 1, 1, "brightness"),
        ({"min": 1, "max": 1000}, 1, 1, "white"),
        # 11-12. Wide offset range snap: proves snap uses actual DP min
        ({"min": 10, "max": 1000}, 1, 10, "brightness"),
        ({"min": 10, "max": 1000}, 1, 10, "white"),
        # 13-14. Normal mid-range value: proves we don't over-clamp
        ({"min": 1, "max": 6}, 128, 3, "brightness"),
        ({"min": 1, "max": 6}, 128, 3, "white"),
        # 15-16. Maximum value: proves upper bound is reachable
        ({"min": 1, "max": 6}, 255, 6, "brightness"),
        ({"min": 1, "max": 6}, 255, 6, "white"),
    ],
)
@pytest.mark.asyncio
async def test_async_turn_on_clamps_low_brightness_to_range_min(
    brightness_range, ha_value, expected_dps, path
):
    """Low non-zero HA brightness should clamp to the first DP range value.

    Tests both the regular brightness path (ATTR_BRIGHTNESS) and the white
    brightness path (ATTR_WHITE) in async_turn_on, ensuring brightness_to_value
    results below the DP minimum are clamped correctly.
    """
    mock_device = AsyncMock()
    mock_device.get_property = Mock()

    if path == "white":
        dps_config = [
            {"id": "1", "name": "switch", "type": "boolean"},
            {
                "id": "2",
                "name": "color_mode",
                "type": "string",
                "mapping": [
                    {"dps_val": "white", "value": "white"},
                    {"dps_val": "colour", "value": "hs"},
                ],
            },
            {
                "id": "3",
                "name": "brightness",
                "type": "integer",
                "range": brightness_range,
            },
        ]
        device_dps = {"1": True, "2": "white", "3": brightness_range["min"]}
        call_kwargs = {"white": ha_value}
        assert_dp = "3"
    else:
        dps_config = [
            {"id": "1", "name": "switch", "type": "boolean"},
            {
                "id": "2",
                "name": "brightness",
                "type": "integer",
                "range": brightness_range,
            },
        ]
        device_dps = {"1": True, "2": brightness_range["min"]}
        call_kwargs = {"brightness": ha_value}
        assert_dp = "2"

    mock_device.get_property.side_effect = lambda arg: device_dps[arg]
    mock_config = Mock()
    config = TuyaEntityConfig(mock_config, {"entity": "light", "dps": dps_config})
    light = TuyaLocalLight(mock_device, config)
    await light.async_turn_on(**call_kwargs)
    mock_device.async_set_properties.assert_called_once_with({assert_dp: expected_dps})


@pytest.mark.parametrize(
    ("brightness_range", "ha_value", "expected_dps", "step"),
    [
        ({"min": 0, "max": 6}, 1, 1, 1),
        ({"min": 0, "max": 255}, 1, 10, 10),
    ],
)
@pytest.mark.asyncio
async def test_async_turn_on_avoids_0_when_0_is_off(
    brightness_range, ha_value, expected_dps, step
):
    """Low non-zero HA brightness should clamp to the first non-off DP range value.

    Tests the regular brightness path (ATTR_BRIGHTNESS), as ATTR_WHITE is not expected
    to be used on a brightness only light, and was tested adequately above.
    """
    mock_device = AsyncMock()
    mock_device.get_property = Mock()

    dps_config = [
        {
            "id": "2",
            "name": "brightness",
            "type": "integer",
            "range": brightness_range,
            "mapping": [{"step": step}],
        },
    ]
    device_dps = {"2": brightness_range["max"]}
    call_kwargs = {"brightness": ha_value}

    mock_device.get_property.side_effect = lambda arg: device_dps[arg]
    mock_config = Mock()
    config = TuyaEntityConfig(mock_config, {"entity": "light", "dps": dps_config})
    light = TuyaLocalLight(mock_device, config)
    await light.async_turn_on(**call_kwargs)
    mock_device.async_set_properties.assert_called_once_with({"2": expected_dps})


@pytest.mark.asyncio
async def test_is_off_when_off_by_brightness():
    """Test that the light appears off when turned off by brightness."""
    mock_device = AsyncMock()
    mock_device.get_property = Mock()
    dps = {"1": 0}
    mock_device.get_property.side_effect = lambda arg: dps[arg]
    mock_config = Mock()
    config = TuyaEntityConfig(
        mock_config,
        {
            "entity": "light",
            "dps": [
                {
                    "id": "1",
                    "name": "brightness",
                    "type": "integer",
                    "range": {"min": 0, "max": 100},
                },
            ],
        },
    )
    light = TuyaLocalLight(mock_device, config)
    assert light.is_on is False
    assert light.brightness == 0


@pytest.mark.parametrize(
    ("rawtype", "invalid_value", "valid_value"),
    [
        ("hex", "ff  00", "ff0000"),
        ("base64", "a", "/wAA"),
    ],
)
@pytest.mark.asyncio
async def test_rgbhsv_invalid_colour_does_not_break_state_or_turn_on(
    rawtype, invalid_value, valid_value
):
    """Malformed colour data doesn't break state, and a full colour replaces it"""
    mock_device = AsyncMock()
    mock_device.get_property = Mock()
    dps = {"1": True, "2": valid_value}
    mock_device.get_property.side_effect = lambda arg: dps[arg]
    config = TuyaEntityConfig(
        Mock(),
        {
            "entity": "light",
            "dps": [
                {"id": "1", "name": "switch", "type": "boolean"},
                {
                    "id": "2",
                    "name": "rgbhsv",
                    "type": rawtype,
                    "format": [{"name": name, "bytes": 1} for name in ("r", "g", "b")],
                },
            ],
        },
    )
    light = TuyaLocalLight(mock_device, config)

    dps["1"] = True
    dps["2"] = invalid_value
    assert light.hs_color is None
    assert light.is_on is True
    await light.async_turn_on(hs_color=(0, 100), brightness=255)
    mock_device.async_set_properties.assert_called_once_with({"2": valid_value})
    mock_device.async_set_properties.reset_mock()
    dps["1"] = False
    await light.async_turn_on(hs_color=(0, 100), brightness=255)
    mock_device.async_set_properties.assert_called_once_with(
        {"1": True, "2": valid_value}
    )


def _hsv_colour_light(dps, separate=False):
    """A light like the Gledopto GL-C-301W: white or colour, hsv colour dp."""
    mock_device = AsyncMock()
    mock_device.get_property = Mock(side_effect=dps.get)
    extra = {"separate_mode_and_values": True} if separate else {}
    config = TuyaEntityConfig(
        Mock(),
        {
            "entity": "light",
            **extra,
            "dps": [
                {"id": "20", "name": "switch", "type": "boolean"},
                {
                    "id": "21",
                    "name": "color_mode",
                    "type": "string",
                    "mapping": [
                        {"dps_val": "white", "value": "color_temp"},
                        {"dps_val": "colour", "value": "hs"},
                    ],
                },
                {
                    "id": "22",
                    "name": "brightness",
                    "type": "integer",
                    "optional": True,
                    "range": {"min": 10, "max": 1000},
                },
                {
                    "id": "23",
                    "name": "color_temp",
                    "type": "integer",
                    "optional": True,
                    "range": {"min": 0, "max": 1000},
                    "mapping": [{"target_range": {"min": 3000, "max": 6500}}],
                },
                {
                    "id": "24",
                    "name": "rgbhsv",
                    "type": "hex",
                    "optional": True,
                    "format": [
                        {"name": "h", "bytes": 2, "range": {"min": 0, "max": 360}},
                        {"name": "s", "bytes": 2, "range": {"min": 0, "max": 1000}},
                        {"name": "v", "bytes": 2, "range": {"min": 0, "max": 1000}},
                    ],
                },
            ],
        },
    )
    return mock_device, TuyaLocalLight(mock_device, config)


@pytest.mark.asyncio
async def test_async_turn_on_hs_without_reported_colour_dp():
    """A light in white mode may never report its colour dp; hs must still work."""
    dps = {"20": False, "21": "white", "22": 500, "23": 375}
    mock_device, light = _hsv_colour_light(dps)

    await light.async_turn_on(hs_color=(7, 100), brightness=255)
    mock_device.async_set_properties.assert_called_once_with(
        {"20": True, "21": "colour", "24": "000703e803e8"}
    )


@pytest.mark.asyncio
async def test_async_turn_on_hs_with_empty_colour_dp():
    """An empty colour dp is as unusable as a missing one."""
    dps = {"20": True, "21": "white", "22": 500, "23": 375, "24": ""}
    mock_device, light = _hsv_colour_light(dps)

    await light.async_turn_on(hs_color=(7, 100), brightness=255)
    mock_device.async_set_properties.assert_called_once_with(
        {"21": "colour", "24": "000703e803e8"}
    )


@pytest.mark.asyncio
async def test_async_turn_on_hs_only_takes_v_from_white_brightness():
    """Without brightness in the call, v comes from the white brightness."""
    dps = {"20": True, "21": "white", "22": 500, "23": 375}
    mock_device, light = _hsv_colour_light(dps)

    await light.async_turn_on(hs_color=(7, 100))
    # white 500 of 10-1000 is HA brightness 126, which is v 494 of 1000
    mock_device.async_set_properties.assert_called_once_with(
        {"21": "colour", "24": "000703e801ee"}
    )


@pytest.mark.asyncio
async def test_async_turn_on_hs_only_with_unknown_brightness(caplog):
    """With no brightness known anywhere, v doesn't jump to full brightness."""
    dps = {"20": True, "21": "white", "23": 375}
    mock_device, light = _hsv_colour_light(dps)

    await light.async_turn_on(hs_color=(7, 100))
    sent = mock_device.async_set_properties.call_args.args[0]
    assert "24" not in sent
    assert "colour not sent" in caplog.text


@pytest.mark.asyncio
async def test_async_turn_on_brightness_without_reported_colour_dp(caplog):
    """Without a colour in the call, an unknown colour dp is not invented."""
    dps = {"20": True, "21": "colour", "22": 500}
    mock_device, light = _hsv_colour_light(dps)

    await light.async_turn_on(brightness=128)
    mock_device.async_set_properties.assert_not_called()
    assert "brightness not sent" in caplog.text


def _sent(mock_device):
    return [c.args[0] for c in mock_device.async_set_properties.call_args_list]


@pytest.mark.asyncio
async def test_separate_turn_on_sets_colour_before_switching_on():
    """Turning on shows the stored state first, so send the colour while off."""
    dps = {"20": False, "21": "white", "22": 1000, "23": 0}
    mock_device, light = _hsv_colour_light(dps, separate=True)

    await light.async_turn_on(hs_color=(7, 100), brightness=255)
    colour = {"24": "000703e803e8"}
    assert _sent(mock_device) == [
        {"21": "colour", **colour},
        colour,
        {"20": True},
    ]


@pytest.mark.asyncio
async def test_separate_turn_on_same_mode_switches_on_last():
    """Without a mode change the values go once, then the switch."""
    dps = {"20": False, "21": "white", "22": 1000, "23": 0}
    mock_device, light = _hsv_colour_light(dps, separate=True)

    await light.async_turn_on(color_temp_kelvin=3000, brightness=128)
    sent = _sent(mock_device)
    assert len(sent) == 2
    assert set(sent[0]) == {"22", "23"}
    assert sent[1] == {"20": True}


@pytest.mark.asyncio
async def test_separate_mode_change_repeats_the_values():
    """A new mode starts at its stored brightness, so send the values again."""
    dps = {"20": True, "21": "colour", "22": 1000, "23": 0, "24": "000703e80078"}
    mock_device, light = _hsv_colour_light(dps, separate=True)

    await light.async_turn_on(color_temp_kelvin=3000, brightness=126)
    sent = _sent(mock_device)
    assert len(sent) == 2
    assert sent[0]["21"] == "white"
    assert sent[1] == {k: v for k, v in sent[0].items() if k != "21"}
    assert "22" in sent[1]


@pytest.mark.asyncio
async def test_separate_no_split_when_on_in_the_same_mode():
    """A plain colour step on a light that is already on is one command."""
    dps = {"20": True, "21": "colour", "22": 1000, "24": "000303e80078"}
    mock_device, light = _hsv_colour_light(dps, separate=True)

    await light.async_turn_on(hs_color=(7, 100), brightness=128)
    assert _sent(mock_device) == [{"24": "000703e801f6"}]


@pytest.mark.asyncio
async def test_separate_turn_off_while_sending_keeps_the_light_off():
    """A turn_off that lands between the parts must not be undone by the switch-on."""
    dps = {"20": False, "21": "white", "22": 1000, "23": 0}
    mock_device, light = _hsv_colour_light(dps, separate=True)
    calls = []

    async def set_properties(props):
        calls.append(props)
        if len(calls) == 1:
            await light.async_turn_off()

    mock_device.async_set_properties.side_effect = set_properties

    await light.async_turn_on(hs_color=(7, 100), brightness=255)
    assert {"20": True} not in calls
