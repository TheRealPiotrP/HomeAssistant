"""Pytest fixture for creating a standard Home Assistant topology."""

from collections import namedtuple

import pytest
from homeassistant.config_entries import ConfigEntry, ConfigEntryState
from homeassistant.const import CONF_API_VERSION, CONF_HOST
from homeassistant.helpers import (
    area_registry as ar,
)
from homeassistant.helpers import (
    device_registry as dr,
)
from homeassistant.helpers import (
    entity_registry as er,
)
from homeassistant.helpers import (
    label_registry as lr,
)

PV_ENTRY_ID = "test-powerview"

Topology = namedtuple("Topology", ["zen35_device", "areas", "labels", "entities"])
Areas = namedtuple("Areas", ["living_room", "kitchen"])
Labels = namedtuple("Labels", ["open", "partial", "closed"])
Entities = namedtuple(
    "Entities",
    [
        "scene_open",
        "scene_partial",
        "scene_closed",
        "noise_scene_kitchen",
        "noise_scene_no_label",
    ],
)


@pytest.fixture
async def hass_topology(hass, mock_zwave_config_entry, sim_powerview_hub):
    """Set up a standard entity topology for integration tests.

    Uses real HA components throughout:
    - The real ``hunterdouglas_powerview`` integration is loaded against the
      SimulatedPowerViewHub, creating real scene entities. Activating them makes
      actual HTTP calls to the sim hub, which records the activation.
    - The integration's schedule switches (home-assistant/core#179126) read and
      write the sim hub's scheduled events over HTTP.
    - "Noise" entities (wrong area, or no label) verify discovery is precise.
    """
    area_reg = ar.async_get(hass)
    label_reg = lr.async_get(hass)
    dev_reg = dr.async_get(hass)
    ent_reg = er.async_get(hass)

    # 1. Create Areas
    area_living_room = area_reg.async_create("Living Room")
    area_kitchen = area_reg.async_create("Kitchen")
    areas = Areas(living_room=area_living_room, kitchen=area_kitchen)

    # 2. Create Labels
    label_open    = label_reg.async_create("Blinds Open")
    label_partial = label_reg.async_create("Blinds Partial")
    label_closed  = label_reg.async_create("Blinds Closed")
    labels = Labels(
        open=label_open.label_id,
        partial=label_partial.label_id,
        closed=label_closed.label_id,
    )
    # 3. Create ZEN35 Device in Living Room
    device = dev_reg.async_get_or_create(
        config_entry_id=mock_zwave_config_entry.entry_id,
        identifiers={("zwave_js", "zen35-node-5")},
        name="ZEN35 Switch",
    )
    device = dev_reg.async_update_device(device.id, area_id=areas.living_room.id)

    # 4. Load the real Hunter Douglas PowerView integration against the sim hub.
    #    This creates real scene entities (scene.open, scene.partial, etc.) backed
    #    by actual HTTP calls to SimulatedPowerViewHub.
    pv_entry = ConfigEntry(
        version=1,
        minor_version=2,  # current config entry version; skips the int→str id migration
        domain="hunterdouglas_powerview",
        title="PowerView Hub",
        data={CONF_HOST: sim_powerview_hub.url.removeprefix("http://"), CONF_API_VERSION: 2},
        options={},
        entry_id=PV_ENTRY_ID,
        state=ConfigEntryState.NOT_LOADED,
        source="user",
        unique_id="SIMHUB001",
        discovery_keys=set(),
        subentries_data={},
    )
    hass.config_entries._entries[pv_entry.entry_id] = pv_entry
    await hass.config_entries.async_setup(pv_entry.entry_id)
    await hass.async_block_till_done()

    # 7. Assign areas and labels to the PowerView scene entities.
    scene_open_entry    = ent_reg.async_get("scene.open")
    scene_partial_entry = ent_reg.async_get("scene.partial")
    scene_closed_entry  = ent_reg.async_get("scene.closed")
    noise_kitchen_entry = ent_reg.async_get("scene.kitchen_open")
    noise_no_label_entry = ent_reg.async_get("scene.living_room_unlabeled")

    ent_reg.async_update_entity(
        scene_open_entry.entity_id,
        area_id=areas.living_room.id,
        labels={labels.open},
    )
    ent_reg.async_update_entity(
        scene_partial_entry.entity_id,
        area_id=areas.living_room.id,
        labels={labels.partial},
    )
    ent_reg.async_update_entity(
        scene_closed_entry.entity_id,
        area_id=areas.living_room.id,
        labels={labels.closed},
    )
    ent_reg.async_update_entity(
        noise_kitchen_entry.entity_id,
        area_id=areas.kitchen.id,
        labels={labels.open},
    )
    ent_reg.async_update_entity(
        noise_no_label_entry.entity_id,
        area_id=areas.living_room.id,
        # intentionally no label
    )
    await hass.async_block_till_done()

    # 8. Put the Living Room schedule switches in the Living Room area, as a user
    #    would. The integration attaches them to the hub device, which has no area.
    for event_id in (48860, 21095, 56009):
        switch_id = ent_reg.async_get_entity_id(
            "switch", "hunterdouglas_powerview", f"SIMHUB001_{event_id}"
        )
        assert switch_id is not None, f"no schedule switch for event {event_id}"
        ent_reg.async_update_entity(switch_id, area_id=areas.living_room.id)
    await hass.async_block_till_done()

    return Topology(
        zen35_device=device,
        areas=areas,
        labels=labels,
        entities=Entities(
            scene_open=scene_open_entry.entity_id,
            scene_partial=scene_partial_entry.entity_id,
            scene_closed=scene_closed_entry.entity_id,
            noise_scene_kitchen=noise_kitchen_entry.entity_id,
            noise_scene_no_label=noise_no_label_entry.entity_id,
        ),
    )
