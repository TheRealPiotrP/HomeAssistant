"""Integration tests for the Zooz ZEN35 → PowerView blueprint.

All services run against real HA components. ``SimulatedZEN35`` registers a
real ``zwave_js.set_config_parameter`` service and stores parameter state so
tests assert on LED state rather than call arguments. ``SimulatedPowerViewHub``
runs a real HTTP server so the real ``hunterdouglas_powerview`` integration,
``rest_command``, and the REST sensor all exercise their full network stack;
tests assert on hub state (scene activations, scheduled event toggles) directly.
"""
import copy
from datetime import timedelta
from unittest.mock import patch

import pytest
from homeassistant.core import CoreState
from homeassistant.helpers import area_registry as ar
from homeassistant.helpers import device_registry as dr

from .conftest import LEDColor, LEDState, ZEN35Param
from .simulations import SimulatedPowerViewHub as Hub


async def _run_actions(hass):
    """Run the blueprint automation by hand, as "Run actions" in the HA UI does."""
    (entity_id,) = hass.states.async_entity_ids("automation")
    await hass.services.async_call(
        "automation", "trigger", {"entity_id": entity_id}, blocking=True
    )


def _fire_button(hass, device_id, button, key_value_raw=0, key_value="KeyPressed"):
    """Fire a ZEN35 Central Scene event shaped like Z-Wave JS v15.32.2+ sends it.

    button is the scene number (1-4 scene buttons, 5 the load button). The label is a
    display name ("Button N"), so the blueprint must match property_key and value_raw.
    """
    hass.bus.async_fire(
        "zwave_js_value_notification",
        {
            "device_id": device_id,
            "command_class": 91,
            "command_class_name": "Central Scene",
            "label": "Switch Button" if button == 5 else f"Button {button}",
            "property": "scene",
            "property_key": f"{button:03d}",
            "value": key_value,
            "value_raw": key_value_raw,
        },
    )


@pytest.mark.parametrize(
    "button_id, scene_id, expected_params",
    [
        (
            1,
            Hub.SCENE_ID_OPEN,
            {
                ZEN35Param.LED1_COLOR: LEDColor.WHITE,
                ZEN35Param.LED1_MODE: LEDState.ON,
                ZEN35Param.LED2_MODE: LEDState.OFF,
                ZEN35Param.LED3_MODE: LEDState.OFF,
            },
        ),
        (
            2,
            Hub.SCENE_ID_PARTIAL,
            {
                ZEN35Param.LED2_COLOR: LEDColor.WHITE,
                ZEN35Param.LED1_MODE: LEDState.OFF,
                ZEN35Param.LED2_MODE: LEDState.ON,
                ZEN35Param.LED3_MODE: LEDState.OFF,
            },
        ),
        (
            3,
            Hub.SCENE_ID_CLOSED,
            {
                ZEN35Param.LED3_COLOR: LEDColor.WHITE,
                ZEN35Param.LED1_MODE: LEDState.OFF,
                ZEN35Param.LED2_MODE: LEDState.OFF,
                ZEN35Param.LED3_MODE: LEDState.ON,
            },
        ),
    ],
    ids=["button1-open-LED1", "button2-partial-LED2", "button3-close-LED3"],
)
async def test_scene_button_activates_scene_and_sets_leds(
    hass,
    hass_topology,
    load_blueprint,
    sim_zen35,
    sim_powerview_hub,
    button_id,
    scene_id,
    expected_params,
):
    """Pressing a scene button (1–3) activates the correct scene and sets the correct LEDs."""
    topology = hass_topology
    device_id = topology.zen35_device.id
    await load_blueprint(topology.zen35_device, topology.labels)

    _fire_button(hass, device_id, button_id)
    await hass.async_block_till_done()

    assert sim_powerview_hub.scene_was_activated(scene_id), \
        f"{button_id}: scene {scene_id} should have been activated on the hub"

    # LED parameters reflect the active button
    assert sim_zen35.total_calls == len(expected_params), \
        f"Expected {len(expected_params)} LED calls, got {sim_zen35.total_calls}"
    for param, value in expected_params.items():
        got = sim_zen35.get_param(device_id, param)
        assert got == value, f"{button_id} param {param}: expected {value}, got {got}"

    # LED4 must not be touched by scene buttons
    assert sim_zen35.get_param(device_id, ZEN35Param.LED4_MODE) is None
    assert sim_zen35.get_param(device_id, ZEN35Param.LED4_COLOR) is None


# ---------------------------------------------------------------------------
# Initialization: theme colors applied on startup / automation reload
# ---------------------------------------------------------------------------

@pytest.mark.parametrize(
    "led_theme, expected_colors",
    [
        (
            "default",
            {
                ZEN35Param.LOAD_COLOR: LEDColor.WHITE,
                ZEN35Param.LED1_COLOR: LEDColor.WHITE,
                ZEN35Param.LED2_COLOR: LEDColor.WHITE,
                ZEN35Param.LED3_COLOR: LEDColor.WHITE,
                ZEN35Param.LED4_COLOR: LEDColor.RED,
            },
        ),
        (
            "rainbow",
            {
                ZEN35Param.LOAD_COLOR: LEDColor.MAGENTA,
                ZEN35Param.LED1_COLOR: LEDColor.BLUE,
                ZEN35Param.LED2_COLOR: LEDColor.GREEN,
                ZEN35Param.LED3_COLOR: LEDColor.YELLOW,
                ZEN35Param.LED4_COLOR: LEDColor.RED,
            },
        ),
    ],
    ids=["init-default-theme", "init-rainbow-theme"],
)
async def test_init_sets_led_colors(
    hass,
    hass_topology,
    load_blueprint,
    sim_zen35,
    led_theme,
    expected_colors,
):
    """On "Run actions", all LED color parameters are set to the theme."""
    topology = hass_topology
    device_id = topology.zen35_device.id
    await load_blueprint(topology.zen35_device, topology.labels, led_theme=led_theme)

    await _run_actions(hass)
    await hass.async_block_till_done()

    for param, value in expected_colors.items():
        got = sim_zen35.get_param(device_id, param)
        assert got == value, f"{led_theme}: param {param} expected {value}, got {got}"


# ---------------------------------------------------------------------------
# Negative tests: label/area mismatches
# ---------------------------------------------------------------------------

@pytest.mark.parametrize(
    "key_value_raw, key_value",
    [(1, "KeyReleased"), (2, "KeyHeldDown"), (3, "KeyPressed2x")],
    ids=["released", "held", "double-tap"],
)
async def test_non_single_press_does_nothing(
    hass,
    hass_topology,
    load_blueprint,
    sim_zen35,
    sim_powerview_hub,
    key_value_raw,
    key_value,
):
    """Only a single press (value_raw 0) acts; release, hold and multi-tap are ignored."""
    topology = hass_topology
    await load_blueprint(topology.zen35_device, topology.labels)

    _fire_button(hass, topology.zen35_device.id, 1, key_value_raw, key_value)
    await hass.async_block_till_done()

    assert not sim_powerview_hub._activated_scenes, \
        f"{key_value}: no scene should be activated"
    assert sim_zen35.total_calls == 0, \
        f"{key_value}: no LED calls expected, got {sim_zen35.total_calls}"


@pytest.mark.parametrize(
    "button_id",
    [1, 2, 3],
    ids=["button1-no_open_label", "button2-no_partial_label", "button3-no_close_label"],
)
async def test_scene_button_no_matching_label_does_nothing(
    hass,
    hass_topology,
    load_blueprint,
    sim_zen35,
    sim_powerview_hub,
    button_id,
):
    """Buttons 1–3 with no scene carrying the expected label — no scene, no LED change."""
    topology = hass_topology
    no_button_ids = topology.labels._replace(
        open="no_such_label",
        partial="no_such_label",
        closed="no_such_label",
    )
    await load_blueprint(topology.zen35_device, no_button_ids)

    _fire_button(hass, topology.zen35_device.id, button_id)
    await hass.async_block_till_done()

    assert not sim_powerview_hub._activated_scenes, \
        f"{button_id}: no scene should be activated when no entity matches the label"
    assert sim_zen35.total_calls == 0, \
        f"{button_id}: no LED calls expected when no entity matches, got {sim_zen35.total_calls}"


@pytest.mark.parametrize(
    "button_id, lr_scene_id, kitchen_scene_id",
    [
        (1, Hub.SCENE_ID_OPEN, Hub.SCENE_ID_KITCHEN_OPEN),
        (2, Hub.SCENE_ID_PARTIAL, None),
        (3, Hub.SCENE_ID_CLOSED,  None),
    ],
    ids=["button1-device_in_kitchen", "button2-device_in_kitchen", "button3-device_in_kitchen"],
)
async def test_scene_with_right_label_but_wrong_area_is_not_activated(
    hass,
    hass_topology,
    load_blueprint,
    sim_zen35,
    sim_powerview_hub,
    button_id,
    lr_scene_id,
    kitchen_scene_id,
):
    """Scene with matching label in a different area than the device must not activate."""
    _ = sim_zen35
    topology = hass_topology

    dr.async_get(hass).async_update_device(
        topology.zen35_device.id, area_id=topology.areas.kitchen.id
    )

    await load_blueprint(topology.zen35_device, topology.labels)

    _fire_button(hass, topology.zen35_device.id, button_id)
    await hass.async_block_till_done()

    assert not sim_powerview_hub.scene_was_activated(lr_scene_id), \
        f"{button_id}: Living Room scene must not activate when device is in Kitchen"

    if kitchen_scene_id is not None:
        assert sim_powerview_hub.scene_was_activated(kitchen_scene_id), \
            f"{button_id}: Kitchen scene must activate when device is in Kitchen"




# ---------------------------------------------------------------------------
# Edge case: device has no area assigned
# ---------------------------------------------------------------------------

@pytest.mark.parametrize(
    "button_id",
    [1, 2, 3, 4, 5],
    ids=["button1-no_area", "button2-no_area", "button3-no_area", "button4-no_area",
         "load-no_area"],
)
async def test_button_does_nothing_when_device_has_no_area(
    hass,
    hass_topology,
    load_blueprint,
    sim_zen35,
    sim_powerview_hub,
    button_id,
):
    """All buttons are no-ops when the ZEN35 device has no area assigned."""
    topology = hass_topology

    dr.async_get(hass).async_update_device(topology.zen35_device.id, area_id=None)
    await load_blueprint(topology.zen35_device, topology.labels)

    _fire_button(hass, topology.zen35_device.id, button_id)
    await hass.async_block_till_done()

    assert not sim_powerview_hub._activated_scenes, \
        f"{button_id}: no scene should activate when device has no area"
    assert sim_zen35.total_calls == 0, \
        f"{button_id}: no LED calls expected when device has no area"


@pytest.mark.parametrize(
    "button_id",
    [1, 2, 3],
    ids=["button1", "button2", "button3"],
)
async def test_scene_buttons_do_not_affect_led4(
    hass,
    hass_topology,
    load_blueprint,
    sim_zen35,
    button_id,
):
    """Pressing a scene button (1–3) must not touch LED4."""
    topology = hass_topology
    device_id = topology.zen35_device.id
    await load_blueprint(topology.zen35_device, topology.labels)

    _fire_button(hass, device_id, button_id)
    await hass.async_block_till_done()

    assert sim_zen35.get_param(device_id, ZEN35Param.LED4_MODE) is None, \
        f"{button_id}: LED4 mode must not be touched by a scene button"
    assert sim_zen35.get_param(device_id, ZEN35Param.LED4_COLOR) is None, \
        f"{button_id}: LED4 color must not be touched by a scene button"


# ---------------------------------------------------------------------------
# Rainbow theme: button press colors
# ---------------------------------------------------------------------------

@pytest.mark.parametrize(
    "button_id, scene_id, expected_color_param, expected_color",
    [
        (1, Hub.SCENE_ID_OPEN,    ZEN35Param.LED1_COLOR, LEDColor.BLUE),
        (2, Hub.SCENE_ID_PARTIAL, ZEN35Param.LED2_COLOR, LEDColor.GREEN),
        (3, Hub.SCENE_ID_CLOSED,  ZEN35Param.LED3_COLOR, LEDColor.YELLOW),
    ],
    ids=["button1-rainbow-blue", "button2-rainbow-green", "button3-rainbow-yellow"],
)
async def test_scene_button_rainbow_theme_sets_correct_color(
    hass,
    hass_topology,
    load_blueprint,
    sim_zen35,
    sim_powerview_hub,
    button_id,
    scene_id,
    expected_color_param,
    expected_color,
):
    """Rainbow theme: each scene button lights up in its assigned color."""
    topology = hass_topology
    device_id = topology.zen35_device.id
    await load_blueprint(topology.zen35_device, topology.labels, led_theme="rainbow")

    _fire_button(hass, device_id, button_id)
    await hass.async_block_till_done()

    assert sim_powerview_hub.scene_was_activated(scene_id), \
        f"{button_id}: scene {scene_id} should have been activated on the hub"
    assert sim_zen35.get_param(device_id, expected_color_param) == expected_color, \
        f"{button_id}: expected color {expected_color} on param {expected_color_param}"


# ---------------------------------------------------------------------------
# Confirm mode: LED turns on then off after timeout
# ---------------------------------------------------------------------------

@pytest.mark.parametrize(
    "button_id, active_mode_param, active_color_param",
    [
        (1, ZEN35Param.LED1_MODE, ZEN35Param.LED1_COLOR),
        (2, ZEN35Param.LED2_MODE, ZEN35Param.LED2_COLOR),
        (3, ZEN35Param.LED3_MODE, ZEN35Param.LED3_COLOR),
    ],
    ids=["button1-confirm", "button2-confirm", "button3-confirm"],
)
async def test_scene_button_confirm_mode_led_turns_off_after_timeout(
    hass,
    hass_topology,
    load_blueprint,
    sim_zen35,
    button_id,
    active_mode_param,
    active_color_param,
):
    """Confirm mode: scene button LED turns on then off after confirm_timeout elapses."""
    topology = hass_topology
    device_id = topology.zen35_device.id
    await load_blueprint(topology.zen35_device, topology.labels, confirm_timeout=0.001)

    _fire_button(hass, device_id, button_id)
    await hass.async_block_till_done()

    # Active LED was set ON then OFF (confirm sequence)
    assert sim_zen35.param_history(device_id, active_mode_param) == [LEDState.ON, LEDState.OFF], \
        f"{button_id}: active LED must go ON then OFF after timeout"

    assert sim_zen35.get_param(device_id, active_color_param) == LEDColor.WHITE

    # LED4 must be turned off (cancels any lingering button 4 confirm flash)
    assert sim_zen35.get_param(device_id, ZEN35Param.LED4_MODE) == LEDState.OFF, \
        f"{button_id}: LED4 must be turned off in confirm mode"


@pytest.mark.parametrize(
    "initial_all_enabled, expected_led4_color",
    [
        (True,  LEDColor.RED),    # all enabled → toggle to disabled → blink red
        (False, LEDColor.WHITE),  # all disabled → toggle to enabled → blink white
    ],
    ids=["button4-confirm-toggle-off", "button4-confirm-toggle-on"],
)
async def test_button4_confirm_mode_led_turns_off_after_timeout(
    hass,
    hass_topology,
    load_blueprint,
    sim_zen35,
    sim_powerview_hub,
    initial_all_enabled,
    expected_led4_color,
):
    """Confirm mode: button 4 blinks (white when opting in, red when opting out) then goes dark."""
    topology = hass_topology
    device_id = topology.zen35_device.id

    if not initial_all_enabled:
        sim_powerview_hub.seed_events([
            {"id": 48860, "enabled": False, "sceneId": 36156},
            {"id": 21095, "enabled": False, "sceneId": 16652},
            {"id": 56009, "enabled": False, "sceneId": 46041},
        ])

    await load_blueprint(topology.zen35_device, topology.labels, confirm_timeout=0.001)

    _fire_button(hass, device_id, 4)
    await hass.async_block_till_done()

    # LED4 color set once to signal the new state
    assert sim_zen35.get_param(device_id, ZEN35Param.LED4_COLOR) == expected_led4_color

    # LED4 mode went ON (flash) then OFF (timeout)
    assert sim_zen35.param_history(device_id, ZEN35Param.LED4_MODE) == [
        LEDState.ON, LEDState.OFF
    ], "LED4 must go ON then OFF after confirm timeout"


# ---------------------------------------------------------------------------
# Load button (scene 5)
# ---------------------------------------------------------------------------

async def test_load_button_confirm_mode_led_turns_on_then_off(
    hass,
    hass_topology,
    load_blueprint,
    sim_zen35,
):
    """Confirm mode: load button LED turns on briefly then turns off."""
    topology = hass_topology
    device_id = topology.zen35_device.id
    await load_blueprint(topology.zen35_device, topology.labels, confirm_timeout=0.001)

    _fire_button(hass, device_id, 5)
    await hass.async_block_till_done()

    assert sim_zen35.param_history(device_id, ZEN35Param.LOAD_MODE) == [
        LEDState.ON, LEDState.OFF
    ], "load LED must go ON then OFF in confirm mode"

    # Load button must also cancel any lingering button 4 confirm flash
    assert sim_zen35.get_param(device_id, ZEN35Param.LED4_MODE) == LEDState.OFF, \
        "load button must turn LED4 off in confirm mode"


async def test_rapid_double_press_not_dropped(
    hass,
    hass_topology,
    load_blueprint,
    sim_zen35,
    sim_powerview_hub,
):
    """A second press while the confirm delay is running must not be dropped.

    With mode: restart, the second press cancels the first run and starts fresh.
    Both presses see the same initial hub state (sensor not refreshed between
    them), so both opt out. Hub ends disabled and LED4 ends dark after the
    second run's confirm timeout.
    """
    topology = hass_topology
    device_id = topology.zen35_device.id
    await load_blueprint(topology.zen35_device, topology.labels, confirm_timeout=0.001)

    _fire_button(hass, device_id, 4)
    _fire_button(hass, device_id, 4)
    await hass.async_block_till_done()

    # Hub ended disabled (both presses saw all-enabled and opted out)
    for event_id in (48860, 21095, 56009):
        assert sim_powerview_hub.get_event(event_id)["enabled"] is False, \
            f"event {event_id}: expected disabled after double opt-out press"

    # LED4 ends dark after the second run's confirm timeout
    assert sim_zen35.param_history(device_id, ZEN35Param.LED4_MODE)[-1] == LEDState.OFF, \
        "LED4 must be OFF after the second run's confirm timeout"


async def test_scene_button_cancels_button4_confirm_flash(
    hass,
    hass_topology,
    load_blueprint,
    sim_zen35,
    sim_powerview_hub,
):
    """Pressing a scene button while button 4's confirm delay is running must turn LED4 off.

    With mode: restart, the scene button press cancels button 4's run mid-delay,
    so the LED4-off call at the end of button 4's sequence never executes.
    The scene button must explicitly turn LED4 off to avoid it staying red indefinitely.
    """
    _ = sim_powerview_hub
    topology = hass_topology
    device_id = topology.zen35_device.id
    await load_blueprint(topology.zen35_device, topology.labels, confirm_timeout=0.001)

    # Button 4 starts its confirm sequence (opts out → red on, delay starts)
    _fire_button(hass, device_id, 4)
    # Immediately fire a scene button — mode: restart cancels button 4's delay
    _fire_button(hass, device_id, 1)
    await hass.async_block_till_done()

    # Scene button must have cancelled button 4's delay and turned LED4 off
    assert sim_zen35.get_param(device_id, ZEN35Param.LED4_MODE) == LEDState.OFF, \
        "LED4 must be OFF after scene button cancels button 4's confirm delay"


async def test_load_button_persistent_mode_no_led_change(
    hass,
    hass_topology,
    load_blueprint,
    sim_zen35,
):
    """Persistent mode: pressing the load button does not touch any LED parameter."""
    topology = hass_topology
    await load_blueprint(topology.zen35_device, topology.labels, confirm_timeout=0)

    _fire_button(hass, topology.zen35_device.id, 5)
    await hass.async_block_till_done()

    assert sim_zen35.total_calls == 0, \
        f"persistent mode: no LED calls expected for load button, got {sim_zen35.total_calls}"


# ---------------------------------------------------------------------------
# PowerView scheduled event integration
# ---------------------------------------------------------------------------

@pytest.mark.parametrize(
    "initial_all_enabled, expected_enabled, expected_led4",
    [
        # Opted in (all enabled) → press → opt out: events disabled, LED4 ON (red)
        (True,  False, LEDState.ON),
        # Opted out (all disabled) → press → opt in: events enabled, LED4 OFF
        (False, True,  LEDState.OFF),
    ],
    ids=["button4-powerview-opts-out", "button4-powerview-opts-in"],
)
async def test_button4_powerview_toggles_scheduled_events(
    hass,
    hass_topology,
    load_blueprint,
    sim_zen35,
    sim_powerview_hub,
    initial_all_enabled,
    expected_enabled,
    expected_led4,
):
    """Button 4 with PowerView hub: PUTs to the hub for each event and updates LED4.

    Verified via real HTTP calls to SimulatedPowerViewHub:
    - Hub event state is updated to the expected enabled value.
    - LED4 mode reflects the new opted-in state.
    """
    topology = hass_topology
    device_id = topology.zen35_device.id

    if not initial_all_enabled:
        sim_powerview_hub.seed_events([
            {"id": 48860, "enabled": False, "sceneId": 36156},
            {"id": 21095, "enabled": False, "sceneId": 16652},
            {"id": 56009, "enabled": False, "sceneId": 46041},
        ])

    await load_blueprint(topology.zen35_device, topology.labels)

    _fire_button(hass, device_id, 4)
    await hass.async_block_till_done()

    # All three hub events updated via real HTTP PUT
    for event_id in (48860, 21095, 56009):
        event = sim_powerview_hub.get_event(event_id)
        assert event is not None
        assert event["enabled"] == expected_enabled, \
            f"event {event_id}: expected enabled={expected_enabled}, got {event['enabled']}"

    # LED4 reflects the new opted-in state
    assert sim_zen35.get_param(device_id, ZEN35Param.LED4_MODE) == expected_led4


async def test_init_sets_led4_from_powerview_sensor(
    hass,
    hass_topology,
    load_blueprint,
    sim_zen35,
    sim_powerview_hub,
):
    """On "Run actions" with PowerView hub, LED4 reflects the sensor's enabled state.

    When all events are disabled (opted out), LED4 should be ON (red).
    Seeding the hub before load_blueprint is sufficient; load_blueprint injects
    the sensor state directly from the hub.
    """
    topology = hass_topology
    device_id = topology.zen35_device.id

    # Seed hub with all disabled; load_blueprint will inject sensor state from hub.
    sim_powerview_hub.seed_events([
        {"id": 48860, "enabled": False, "sceneId": 36156},
        {"id": 21095, "enabled": False, "sceneId": 16652},
        {"id": 56009, "enabled": False, "sceneId": 46041},
    ])

    await load_blueprint(topology.zen35_device, topology.labels)

    await _run_actions(hass)
    await hass.async_block_till_done()

    assert sim_zen35.get_param(device_id, ZEN35Param.LED4_MODE) == LEDState.ON, \
        "LED4 must be ON (red) when all events are disabled (opted out)"
    assert sim_zen35.get_param(device_id, ZEN35Param.LED1_MODE) == LEDState.OFF
    assert sim_zen35.get_param(device_id, ZEN35Param.LED2_MODE) == LEDState.OFF
    assert sim_zen35.get_param(device_id, ZEN35Param.LED3_MODE) == LEDState.OFF


async def test_init_sets_led4_off_when_powerview_enabled(
    hass,
    hass_topology,
    load_blueprint,
    sim_zen35,
    sim_powerview_hub,
):
    """On "Run actions" with PowerView hub, LED4 is OFF when all events are enabled."""
    _ = sim_powerview_hub
    topology = hass_topology
    device_id = topology.zen35_device.id
    # Topology seeds hub with all enabled; REST sensor polled during topology setup.

    await load_blueprint(topology.zen35_device, topology.labels)

    await _run_actions(hass)
    await hass.async_block_till_done()

    assert sim_zen35.get_param(device_id, ZEN35Param.LED4_MODE) == LEDState.OFF, \
        "LED4 must be OFF when all events are enabled (opted in)"
    assert sim_zen35.get_param(device_id, ZEN35Param.LED1_MODE) == LEDState.OFF
    assert sim_zen35.get_param(device_id, ZEN35Param.LED2_MODE) == LEDState.OFF
    assert sim_zen35.get_param(device_id, ZEN35Param.LED3_MODE) == LEDState.OFF


async def test_init_led4_always_off_in_confirm_mode(
    hass,
    hass_topology,
    load_blueprint,
    sim_zen35,
    sim_powerview_hub,
):
    """In confirm mode, LED4 is always OFF after init regardless of scheduled event state.

    In persistent mode, LED4 reflects opted-out state (ON = red). In confirm mode,
    there is no persistent LED state, so LED4 must always start dark after a restart.
    """
    topology = hass_topology
    device_id = topology.zen35_device.id

    # Seed hub with all events disabled (opted out) — in persistent mode this would
    # cause LED4 to be set ON (red), but in confirm mode it must stay OFF.
    sim_powerview_hub.seed_events([
        {"id": 48860, "enabled": False, "sceneId": 36156},
        {"id": 21095, "enabled": False, "sceneId": 16652},
        {"id": 56009, "enabled": False, "sceneId": 46041},
    ])

    await load_blueprint(topology.zen35_device, topology.labels, confirm_timeout=0.001)

    await _run_actions(hass)
    await hass.async_block_till_done()

    assert sim_zen35.get_param(device_id, ZEN35Param.LED4_MODE) == LEDState.OFF, \
        "LED4 must be OFF after init in confirm mode, even when events are disabled"


async def _reload_automations(hass, *configs):
    """Reload automations from the given configs, as saving one in the UI does."""
    with patch(
        "homeassistant.config.load_yaml_config_file",
        return_value={"automation": list(configs)},
    ):
        await hass.services.async_call("automation", "reload", blocking=True)
    await hass.async_block_till_done()


async def test_automation_reload_does_not_rewrite_leds(
    hass,
    hass_topology,
    load_blueprint,
    sim_zen35,
    freezer,
):
    """Saving another automation reloads them all; that must not rewrite this ZEN35's LEDs.

    The settings live in the ZEN35 and survive a reload. Rewriting them on every
    reload made every ZEN35 in the house flash each time any automation was saved.
    """
    topology = hass_topology
    config = await load_blueprint(topology.zen35_device, topology.labels)
    freezer.tick(timedelta(minutes=5))

    # Reload with this automation unchanged and another automation added.
    other = {
        "id": "other_automation",
        "triggers": [{"trigger": "event", "event_type": "unrelated"}],
        "actions": [],
    }
    await _reload_automations(hass, config, other)

    assert sim_zen35.total_calls == 0, "an unrelated reload must not write ZEN35 parameters"


async def test_theme_change_is_applied_on_save(
    hass,
    hass_topology,
    load_blueprint,
    sim_zen35,
    freezer,
):
    """Changing this automation's LED theme re-applies the LEDs when it is saved.

    A changed automation is re-created on reload, so its init runs at once; the
    switch never keeps the old theme while the automation says the new one.
    """
    topology = hass_topology
    device_id = topology.zen35_device.id
    config = await load_blueprint(topology.zen35_device, topology.labels)
    freezer.tick(timedelta(minutes=5))

    changed = copy.deepcopy(config)
    changed["use_blueprint"]["input"]["led_theme"] = "rainbow"
    await _reload_automations(hass, changed)

    expected = {
        ZEN35Param.LOAD_COLOR: LEDColor.MAGENTA,
        ZEN35Param.LED1_COLOR: LEDColor.BLUE,
        ZEN35Param.LED2_COLOR: LEDColor.GREEN,
        ZEN35Param.LED3_COLOR: LEDColor.YELLOW,
        ZEN35Param.LED4_COLOR: LEDColor.RED,
        # rainbow + persistent: scene LEDs on
        ZEN35Param.LED1_MODE: LEDState.ON,
        ZEN35Param.LED2_MODE: LEDState.ON,
        ZEN35Param.LED3_MODE: LEDState.ON,
    }
    for param, value in expected.items():
        got = sim_zen35.get_param(device_id, param)
        assert got == value, f"after theme change: param {param} expected {value}, got {got}"


# ---------------------------------------------------------------------------
# homeassistant.start trigger
# ---------------------------------------------------------------------------

async def test_init_triggered_by_homeassistant_start(
    hass,
    hass_topology,
    load_blueprint,
    sim_zen35,
):
    """homeassistant.start trigger initializes LEDs when HA finishes starting up.

    The homeassistant.start trigger only fires if it is armed before
    EVENT_HOMEASSISTANT_STARTED. An automation loaded while HA is not running arms its
    triggers in a startup job, which HA runs between EVENT_HOMEASSISTANT_START and
    EVENT_HOMEASSISTANT_STARTED. We load the automation with hass in
    CoreState.not_running and then run HA's real startup sequence (hass.async_start),
    so the trigger is armed and fires exactly as on a real restart.
    """
    topology = hass_topology
    device_id = topology.zen35_device.id

    # Simulate HA not yet running — automation defers arming its triggers to startup
    hass.set_state(CoreState.not_running)
    await load_blueprint(topology.zen35_device, topology.labels)

    # No params should be set yet — init hasn't run (homeassistant.start hasn't fired)
    assert sim_zen35.total_calls == 0, \
        "Init must not run before EVENT_HOMEASSISTANT_STARTED when loaded during startup"

    # HA's real startup: START → startup jobs arm the triggers → STARTED
    # → homeassistant.start trigger fires → init branch runs
    await hass.async_start()
    await hass.async_block_till_done()

    expected = {
        ZEN35Param.LOAD_COLOR: LEDColor.WHITE,
        ZEN35Param.LED1_COLOR: LEDColor.WHITE,
        ZEN35Param.LED2_COLOR: LEDColor.WHITE,
        ZEN35Param.LED3_COLOR: LEDColor.WHITE,
        ZEN35Param.LED4_COLOR: LEDColor.RED,
        ZEN35Param.LED1_MODE: LEDState.OFF,
        ZEN35Param.LED2_MODE: LEDState.OFF,
        ZEN35Param.LED3_MODE: LEDState.OFF,
    }
    for param, value in expected.items():
        got = sim_zen35.get_param(device_id, param)
        assert got == value, f"homeassistant.start: param {param} expected {value}, got {got}"


# ---------------------------------------------------------------------------
# Button 4 edge cases
# ---------------------------------------------------------------------------

async def test_button4_does_nothing_when_no_scheduled_event_ids(
    hass,
    hass_topology,
    load_blueprint,
    sim_zen35,
    sim_powerview_hub,
):
    """Button 4 is a no-op when no scene in the area has a scheduledEvent_id attribute."""
    topology = hass_topology
    device_id = topology.zen35_device.id

    # Strip scheduledEvent_id from all area scenes so room_sched_ids resolves to []
    for entity_id in (
        topology.entities.scene_open,
        topology.entities.scene_partial,
        topology.entities.scene_closed,
    ):
        state = hass.states.get(entity_id)
        stripped = {k: v for k, v in state.attributes.items() if k != "scheduledEvent_id"}
        hass.states.async_set(entity_id, state.state, stripped)

    await load_blueprint(topology.zen35_device, topology.labels)

    _fire_button(hass, device_id, 4)
    await hass.async_block_till_done()

    assert sim_zen35.total_calls == 0, \
        "No LED calls expected when no scheduled event IDs exist in the area"
    for event_id in (48860, 21095, 56009):
        assert sim_powerview_hub.get_event(event_id)["enabled"] is True, \
            f"event {event_id}: must remain unchanged when button 4 is a no-op"


async def test_button4_does_nothing_when_powerview_not_integrated(
    hass,
    mock_zwave_config_entry,
    load_blueprint,
    sim_zen35,
):
    """Button 4 is a no-op when the PowerView integration is not loaded (hub_url is empty).

    Without hunterdouglas_powerview loaded, integration_entities() returns [] and
    hub_url resolves to '', so room_sched_ids is [] and button 4's condition fails.
    """
    from types import SimpleNamespace

    area_reg = ar.async_get(hass)
    dev_reg = dr.async_get(hass)

    area = area_reg.async_create("No PV Room")
    device = dev_reg.async_get_or_create(
        config_entry_id=mock_zwave_config_entry.entry_id,
        identifiers={("zwave_js", "zen35-no-pv")},
        name="ZEN35 No PV",
    )
    device = dev_reg.async_update_device(device.id, area_id=area.id)

    labels = SimpleNamespace(open="dummy_open", partial="dummy_partial", closed="dummy_closed")
    await load_blueprint(device, labels)

    _fire_button(hass, device.id, 4)
    await hass.async_block_till_done()

    assert sim_zen35.total_calls == 0, \
        "Button 4 must not change any LED when PowerView integration is not loaded"


# ---------------------------------------------------------------------------
# Rainbow persistent mode — all scene LEDs stay ON
# ---------------------------------------------------------------------------

async def test_rainbow_persistent_init_leds_all_on(
    hass,
    hass_topology,
    load_blueprint,
    sim_zen35,
):
    """In rainbow+persistent mode, init sets LED1–3 to ON (not OFF)."""
    topology = hass_topology
    device_id = topology.zen35_device.id

    await load_blueprint(topology.zen35_device, topology.labels, led_theme="rainbow")

    await _run_actions(hass)
    await hass.async_block_till_done()

    assert sim_zen35.get_param(device_id, ZEN35Param.LED1_MODE) == LEDState.ON
    assert sim_zen35.get_param(device_id, ZEN35Param.LED2_MODE) == LEDState.ON
    assert sim_zen35.get_param(device_id, ZEN35Param.LED3_MODE) == LEDState.ON


@pytest.mark.parametrize(
    "button_id, active_param, others",
    [
        (1, ZEN35Param.LED1_MODE, [ZEN35Param.LED2_MODE, ZEN35Param.LED3_MODE]),
        (2, ZEN35Param.LED2_MODE, [ZEN35Param.LED1_MODE, ZEN35Param.LED3_MODE]),
        (3, ZEN35Param.LED3_MODE, [ZEN35Param.LED1_MODE, ZEN35Param.LED2_MODE]),
    ],
    ids=["button1-rainbow-persistent", "button2-rainbow-persistent", "button3-rainbow-persistent"],
)
async def test_rainbow_persistent_button_keeps_all_leds_on(
    hass,
    hass_topology,
    load_blueprint,
    sim_zen35,
    sim_powerview_hub,
    button_id,
    active_param,
    others,
):
    """In rainbow+persistent mode, pressing a scene button leaves all LEDs ON."""
    _ = sim_powerview_hub
    topology = hass_topology
    device_id = topology.zen35_device.id

    await load_blueprint(topology.zen35_device, topology.labels, led_theme="rainbow")

    _fire_button(hass, device_id, button_id)
    await hass.async_block_till_done()

    assert sim_zen35.get_param(device_id, active_param) == LEDState.ON
    for param in others:
        assert sim_zen35.get_param(device_id, param) == LEDState.ON, \
            f"{button_id}: param {param} should stay ON in rainbow persistent mode"


async def test_rainbow_persistent_button4_keeps_scene_leds_on(
    hass,
    hass_topology,
    load_blueprint,
    sim_zen35,
    sim_powerview_hub,
):
    """In rainbow+persistent mode, button 4 leaves LED1–3 ON after toggling events."""
    _ = sim_powerview_hub
    topology = hass_topology
    device_id = topology.zen35_device.id

    await load_blueprint(topology.zen35_device, topology.labels, led_theme="rainbow")

    _fire_button(hass, device_id, 4)
    await hass.async_block_till_done()

    assert sim_zen35.get_param(device_id, ZEN35Param.LED1_MODE) == LEDState.ON
    assert sim_zen35.get_param(device_id, ZEN35Param.LED2_MODE) == LEDState.ON
    assert sim_zen35.get_param(device_id, ZEN35Param.LED3_MODE) == LEDState.ON


async def test_rainbow_confirm_mode_leds_still_blink_and_off(
    hass,
    hass_topology,
    load_blueprint,
    sim_zen35,
    sim_powerview_hub,
):
    """Rainbow+confirm mode: pressed LED blinks briefly then turns off (unchanged behavior)."""
    _ = sim_powerview_hub
    topology = hass_topology
    device_id = topology.zen35_device.id

    await load_blueprint(
        topology.zen35_device, topology.labels,
        led_theme="rainbow", confirm_timeout=0.001,
    )

    _fire_button(hass, device_id, 1)
    await hass.async_block_till_done()

    # After timeout, LED1 should be OFF (confirm mode, not persistent)
    assert sim_zen35.get_param(device_id, ZEN35Param.LED1_MODE) == LEDState.OFF
