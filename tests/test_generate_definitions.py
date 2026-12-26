"""Tests for generated definitions.

Ensures generated entities expose readable/writable flags, MRA enum keys,
and unique enum value labels.
"""

from collections.abc import Iterator
from dataclasses import replace
from importlib import import_module
from pathlib import Path

import pytest

from pyhems import (
    REGISTRY,
    BinaryCodec,
    DeviceClass,
    EntityDefinition,
    EnumCodec,
    Indication,
    PropertyRole,
    Quantity,
    ValueKind,
    decode_collection_page,
    get_codec,
    get_codec_for_epc,
)
from pyhems._definitions_generated import _merge_entities
from pyhems.definitions import PropertyValueDefinition

_generate_definitions = import_module("scripts.generate_definitions")


def _all_entities() -> Iterator[EntityDefinition]:
    for entities in REGISTRY.entities.values():
        yield from entities


def test_all_entities_are_readable_or_writable() -> None:
    for ent in _all_entities():
        assert isinstance(ent.readable, bool), ent.id
        assert isinstance(ent.writable, bool), ent.id
        assert ent.readable or ent.writable, ent.id


def test_device_class_enum_matches_registry() -> None:
    assert {device_class.value for device_class in DeviceClass} == set(REGISTRY.devices)


def test_device_class_enum_uses_mra_and_custom_short_names() -> None:
    assert DeviceClass.HOME_AIR_CONDITIONER.value == 0x0130
    assert DeviceClass.COMBINATION_MICROWAVE_OVEN.value == 0x03B8
    assert DeviceClass.USER_DEFINED_0F01.value == 0x0F01
    assert DeviceClass.USER_DEFINED_0F02.value == 0x0F02


def test_enum_values_are_unique() -> None:
    for ent in _all_entities():
        if not ent.enum_values:
            continue
        names_en = [v.name_en for v in ent.enum_values]
        assert len(names_en) == len(set(names_en)), (
            f"Duplicate 'name_en' in enum_values of {ent.id}: {names_en}"
        )
        names_ja = [v.name_ja for v in ent.enum_values]
        assert len(names_ja) == len(set(names_ja)), (
            f"Duplicate 'name_ja' in enum_values of {ent.id}: {names_ja}"
        )


def test_common_operation_status_access() -> None:
    """Operation status (0x80) is a common superClass property on every device."""
    entities = {e.epc: e for e in REGISTRY.entities[0x0602]}
    op = entities[0x80]
    assert op.readable
    assert op.writable
    mra_tv = Path("mra/devices/0x0602.json")
    assert mra_tv.exists(), "MRA file for TV must exist"


def test_create_numeric_encoder_uint16_with_scale() -> None:
    """NumericCodec should reverse scale."""
    from pyhems import NumericCodec

    codec = NumericCodec(
        mra_format="uint16", scale=0.1, minimum=None, maximum=None, byte_offset=0
    )
    assert codec.encode(12.3) == b"\x00{"


def test_create_numeric_encoder_out_of_range_raises_value_error() -> None:
    """NumericCodec should reject values outside format range."""
    from pyhems import NumericCodec

    codec = NumericCodec(
        mra_format="uint8", scale=1.0, minimum=None, maximum=None, byte_offset=0
    )
    with pytest.raises(ValueError, match="out of range"):
        codec.encode(300)


def test_object_property_is_split_into_flat_entities() -> None:
    """Class 0x0287 EPC 0xD0 (kWh + R/T current) splits by byte_offset.

    Confirms the fixed-layout MRA "object" splitting feature: one EPC that
    packs multiple scalar fields into a single EDT (measurement channel 1:
    cumulative kWh + two instantaneous currents) becomes three flat
    EntityDefinition entries instead of being dropped entirely.
    """
    entities = {e.id: e for e in REGISTRY.entities[0x0287] if e.epc == 0xD0}
    assert set(entities) == {
        "class_0287_epc_d0",
        "class_0287_epc_d0_04",
        "class_0287_epc_d0_06",
    }

    kwh = entities["class_0287_epc_d0"]
    assert kwh.byte_offset == 0
    assert kwh.format == "uint32"
    assert kwh.unit == "kWh"
    assert kwh.coefficient_epcs == (0xC2,)

    current_r = entities["class_0287_epc_d0_04"]
    assert current_r.byte_offset == 4
    assert current_r.format == "int16"
    assert current_r.unit == "A"
    assert current_r.coefficient_epcs is None

    current_t = entities["class_0287_epc_d0_06"]
    assert current_t.byte_offset == 6
    assert current_t.format == "int16"


def test_coefficient_reference_epc_gets_numeric_values() -> None:
    """EPC 0xC2 (unit for cumulative electric energy) becomes a numeric_values table."""
    entities = {e.epc: e for e in REGISTRY.entities[0x0287]}
    unit_entity = entities[0xC2]
    assert unit_entity.format is None
    assert unit_entity.enum_values == ()
    assert unit_entity.numeric_values
    values_by_edt = {nv.edt: nv.value for nv in unit_entity.numeric_values}
    assert values_by_edt[0x00] == 1
    assert values_by_edt[0x01] == 0.1
    assert values_by_edt[0x0D] == 10000


def test_scalar_cumulative_energy_carries_coefficient_epcs() -> None:
    """EPC 0xC0/0xC1 (cumulative energy) reference EPC 0xC2 as their unit."""
    entities = {e.epc: e for e in REGISTRY.entities[0x0287]}
    assert entities[0xC0].coefficient_epcs == (0xC2,)
    assert entities[0xC1].coefficient_epcs == (0xC2,)

    # Class 0x0288 (low-voltage smart meter) references two coefficient EPCs.
    smart_meter_entities = {e.epc: e for e in REGISTRY.entities[0x0288]}
    assert smart_meter_entities[0xE0].coefficient_epcs == (0xD3, 0xE1)


def test_atomic_paired_range_selector_is_not_split() -> None:
    """EPC 0xB2 (paired with the unsupported 0xB3 channel list) stays dropped.

    Object splitting must not expose a channel-range-selector config entity
    for a list result (EPC 0xB3) that pyhems does not yet support decoding.
    """
    epcs = {e.epc for e in REGISTRY.entities[0x0287]}
    assert 0xB2 not in epcs
    assert 0xB3 not in epcs


def _entity(class_code: int, epc: int) -> EntityDefinition:
    return next(e for e in REGISTRY.entities[class_code] if e.epc == epc)


@pytest.mark.parametrize(
    ("class_code", "class_epcs"),
    [
        (
            0x0261,
            {
                0x90,
                0xD0,
                0xD1,
                0xD2,
                0xE0,
                0xE1,
                0xE2,
                0xE3,
                0xE5,
                0xE8,
                0xE9,
                0xEA,
                0xED,
                0xEE,
                0xEF,
            },
        ),
        (
            0x0264,
            {0xD0, 0xD1, 0xD2, 0xE0, 0xE1, 0xE3, 0xE5, 0xE8, 0xE9, 0xEA, 0xEE, 0xEF},
        ),
        (
            0x0265,
            {
                0x90,
                0xC0,
                0xC1,
                0xD0,
                0xD1,
                0xD2,
                0xD4,
                0xE0,
                0xE1,
                0xE3,
                0xE5,
                0xE8,
                0xE9,
                0xEA,
                0xEE,
                0xEF,
            },
        ),
        (0x0266, {0xD0, 0xD1, 0xD2, 0xE0, 0xE1, 0xE3, 0xE8, 0xE9, 0xEA, 0xEE, 0xEF}),
    ],
)
def test_custom_cover_class_properties(class_code: int, class_epcs: set[int]) -> None:
    """Each class has its own specified properties alongside the superclass."""
    common_epcs = {entity.epc for entity in REGISTRY.entities[0x0602]}
    entities = {entity.epc: entity for entity in REGISTRY.entities[class_code]}
    assert set(entities) - common_epcs == class_epcs
    assert entities[0x80].readable
    assert entities[0x89].format == "uint16"
    assert get_codec(entities[0x89]).decode(b"\x04\x02") == 0x0402
    assert get_codec(entities[0x89]).decode(b"\x45\x02") == 0x4502
    assert entities[0xE0].readable
    assert entities[0xE0].writable
    assert entities[0xE1].minimum == 0
    assert entities[0xE1].maximum == 100
    assert entities[0xE8].readable
    assert not entities[0xE8].writable
    assert entities[0xEA].readable
    assert not entities[0xEA].writable
    assert get_codec(entities[0xEA]).decode(b"\x45") == "intermediate_stop"
    assert get_codec(entities[0xD2]).encode(253) == b"\xfd"
    with pytest.raises(ValueError, match="out of range"):
        get_codec(entities[0xD2]).encode(254)


def test_custom_cover_class_specific_properties() -> None:
    """Shutter, window and door-only values must not leak to other classes."""
    shutter = REGISTRY.entities[0x0261]
    assert get_codec(_entity(0x0261, 0xE9)).decode(b"\x45") == "slit_opening"
    assert get_codec(_entity(0x0264, 0xE9)).decode(b"\x45") is None
    assert get_codec(_entity(0x0261, 0xED)).decode(b"\x31") == "level_1"
    assert get_codec(_entity(0x0265, 0xC1)).decode(b"\x41") is True
    assert get_codec(_entity(0x0265, 0xC1)).decode(b"\x42") is False
    assert any(entity.epc == 0xE2 for entity in shutter)
    assert all(entity.epc != 0xD5 for entity in REGISTRY.entities[0x0266])


def test_role_defaults_to_primary() -> None:
    """A property absent from property_roles.xlsx defaults to PRIMARY."""
    assert _entity(0x0130, 0xBB).role is PropertyRole.PRIMARY  # room temperature


def test_curated_diagnostic_property_has_status_role() -> None:
    """A property curated in property_roles.xlsx as DIAGNOSTIC maps to STATUS."""
    assert _entity(0x026F, 0xE7).role is PropertyRole.STATUS  # battery level


def test_curated_config_property_has_setting_role() -> None:
    """A property curated in property_roles.xlsx as CONFIG maps to SETTING."""
    assert _entity(0x0130, 0x87).role is PropertyRole.SETTING  # current limit


def test_common_instantaneous_power_has_instantaneous_role() -> None:
    """A common fast-changing measurement is curated as INSTANTANEOUS."""
    assert _entity(0x0130, 0x84).role is PropertyRole.INSTANTANEOUS


def test_writable_instantaneous_named_setting_is_not_instantaneous_role() -> None:
    """Regression: a writable setting whose name contains "instantaneous".

    Must not be misclassified as a fast-poll INSTANTANEOUS role, even though
    a name-only heuristic would match it.
    """
    entity = _entity(0x02A7, 0xCC)
    assert entity.writable
    assert entity.role is PropertyRole.SETTING


def test_custom_define_uses_stable_scope_and_offset_ids() -> None:
    """Manufacturer-specific custom definitions include scope and offset in IDs."""
    entities = {
        entity.id: entity
        for entity in REGISTRY.entities[0x0135]
        if entity.epc == 0xF1 and entity.manufacturer_code == 0x000005
    }
    assert set(entities) == {
        "class_0135_epc_f1_000005_01",
        "class_0135_epc_f1_000005_03",
        "class_0135_epc_f1_000005_04",
        "class_0135_epc_f1_000005_1c",
    }
    assert all(entity.manufacturer_code == 0x000005 for entity in entities.values())


def test_panasonic_air_cleaner_vendor_definitions() -> None:
    """Panasonic 0x0000FE air cleaner vendor EPCs 0xF0-0xF6 are generated."""
    entities = {
        entity.epc: entity
        for entity in REGISTRY.entities[0x0135]
        if entity.manufacturer_code == 0x0000FE
    }
    assert set(entities) == {0xF0, 0xF1, 0xF2, 0xF3, 0xF4, 0xF5, 0xF6}

    assert get_codec(entities[0xF0]).decode(b"\x48") == "rapidHumidification"
    assert get_codec(entities[0xF1]).decode(b"\x00") == "off"
    assert get_codec(entities[0xF1]).decode(b"\x32") == "standard"
    assert isinstance(get_codec(entities[0xF2]), EnumCodec)
    assert get_codec(entities[0xF2]).decode(b"\x42") == "odor"
    assert get_codec(entities[0xF2]).decode(b"\x43") == "houseDust"
    assert isinstance(get_codec(entities[0xF3]), BinaryCodec)
    assert get_codec(entities[0xF3]).decode(b"\x41") is True
    assert isinstance(get_codec(entities[0xF4]), BinaryCodec)
    assert get_codec(entities[0xF4]).decode(b"\x42") is False
    assert get_codec(entities[0xF5]).decode(b"\x19\x18") == 25
    assert get_codec(entities[0xF6]).decode(b"\x20\x21") == 32


@pytest.mark.parametrize("class_code", [0x0279, 0x027E])
def test_nichicon_f5_instantaneous_power_definitions(class_code: int) -> None:
    """Nichicon F5 exposes grid power and house consumption for both device classes."""
    entities = sorted(
        (
            entity
            for entity in REGISTRY.entities[class_code]
            if entity.epc == 0xF5 and entity.manufacturer_code == 0x00006C
        ),
        key=lambda entity: entity.byte_offset,
    )

    assert [
        (entity.byte_offset, entity.format, entity.unit, entity.role)
        for entity in entities
    ] == [
        (0, "int32", "W", PropertyRole.INSTANTANEOUS),
        (4, "int32", "W", PropertyRole.INSTANTANEOUS),
    ]


def test_entity_groups_merge_with_later_epcs_winning() -> None:
    """Later entity groups replace all earlier entities for matching EPCs."""
    operation_status = _entity(0x0602, 0x80)
    instantaneous_power = _entity(0x0602, 0x84)
    replacement = replace(operation_status, id="replacement")

    assert _merge_entities((operation_status, instantaneous_power), (replacement,)) == (
        instantaneous_power,
        replacement,
    )


def test_two_value_enum_codecs_use_normalized_keys() -> None:
    """Only normalized boolean enums use BinaryCodec."""
    for entities in REGISTRY.entities.values():
        for entity in entities:
            if len(entity.enum_values) != 2:
                continue
            codec = get_codec(entity)
            if entity.is_binary:
                assert {value.key for value in entity.enum_values} == {"true", "false"}
                assert isinstance(codec, BinaryCodec)
            else:
                assert isinstance(codec, EnumCodec)


def test_custom_ventilation_function_normalizes_boolean_values() -> None:
    """The VAV ventilation setting maps its OFF/ON EDTs to false/true."""
    entity = _entity(0x0F01, 0xC0)
    assert tuple((value.edt, value.key) for value in entity.enum_values) == (
        (0x31, "false"),
        (0x42, "true"),
    )
    codec = get_codec_for_epc(0x0F01, 0xC0, manufacturer_code=entity.manufacturer_code)
    assert codec.decode(b"\x31") is False
    assert codec.decode(b"\x42") is True


def test_custom_filter_replacement_alarm_maps_and_resets() -> None:
    """Mitsubishi 0x0F01 EPC 0xCF maps the alarm and clears it with 0x42."""
    entity = _entity(0x0F01, 0xCF)
    assert entity.manufacturer_code == 0x000006
    assert entity.readable
    assert entity.writable
    assert tuple((value.edt, value.key) for value in entity.enum_values) == (
        (0x41, "true"),
        (0x42, "false"),
    )

    codec = get_codec_for_epc(0x0F01, 0xCF, manufacturer_code=0x000006)
    assert isinstance(codec, BinaryCodec)
    assert codec.decode(b"\x41") is True
    assert codec.decode(b"\x42") is False
    assert codec.encode(False) == b"\x42"


def test_custom_define_overrides_common_epc_for_its_class() -> None:
    """A custom class definition replaces the matching common EPC."""
    entities = [entity for entity in REGISTRY.entities[0x0F02] if entity.epc == 0x8F]
    assert len(entities) == 1
    entity = entities[0]
    assert entity.id == "class_0f02_epc_8f_000006"
    assert entity.manufacturer_code == 0x000006
    # The common 0x8F decodes 0x42 as False.
    assert (
        get_codec_for_epc(0x0F02, 0x8F, manufacturer_code=0x000006).decode(b"\x42")
        is True
    )


def test_custom_patch_preserves_unspecified_mra_values() -> None:
    """A label-only patch leaves the MRA Japanese label unchanged."""
    entity = _entity(0x0134, 0xE0)
    values = {value.key: value for value in entity.enum_values}
    assert values["false"].name_en == "Heat exchanger OFF"
    assert values["false"].name_ja == "熱交換機OFF"


def test_check_generated_source_accepts_matching_file(tmp_path: Path) -> None:
    """The generator check accepts a generated file with matching content."""
    generated_path = tmp_path / "_definitions_generated.py"
    generated_path.write_text("generated\n", encoding="utf-8")

    assert _generate_definitions._check_generated_source(generated_path, "generated\n")


def test_check_generated_source_rejects_stale_file(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """The generator check rejects a generated file with stale content."""
    generated_path = tmp_path / "_definitions_generated.py"
    generated_path.write_text("stale\n", encoding="utf-8")

    assert not _generate_definitions._check_generated_source(
        generated_path, "generated\n"
    )
    assert "Generated definitions are out of date" in capsys.readouterr().out


@pytest.mark.parametrize(
    "class_code",
    [0x0001, 0x0135, 0x06FF, 0x0F01],
)
def test_custom_class_code_allows_supported_class_groups(class_code: int) -> None:
    """Custom definitions accept only supported class group codes."""
    assert (
        _generate_definitions._validate_custom_class_code(
            class_code, "Custom definition"
        )
        == class_code
    )


@pytest.mark.parametrize("class_code", [0x0701, 0x0E01, 0x1001])
def test_custom_class_code_rejects_unsupported_class_groups(class_code: int) -> None:
    """Custom definitions reject unsupported class group codes."""
    with pytest.raises(ValueError, match="class group 0x00-0x06 or 0x0F"):
        _generate_definitions._validate_custom_class_code(
            class_code, "Custom definition"
        )


@pytest.mark.parametrize(
    ("class_code", "epc", "manufacturer_code"),
    [
        (0x0135, 0x80, None),
        (0x0135, 0xEF, None),
        (0x0135, 0xF0, 0x000001),
        (0x0135, 0xFF, 0x000001),
        (0x0F01, 0x80, 0x000001),
        (0x0F01, 0xEF, 0x000001),
        (0x0F01, 0xF0, 0x000001),
        (0x0F01, 0xFF, 0x000001),
    ],
)
def test_custom_property_accepts_supported_scopes(
    class_code: int, epc: int, manufacturer_code: int | None
) -> None:
    """Custom properties accept only valid EPC and manufacturer scopes."""
    entry = {"epc": epc}
    if manufacturer_code is not None:
        entry["manufacturer_code"] = manufacturer_code
    assert _generate_definitions._validate_custom_property(class_code, entry) == (
        epc,
        manufacturer_code,
    )


@pytest.mark.parametrize(
    ("class_code", "epc", "manufacturer_code", "message"),
    [
        (0x0135, 0x7F, None, "epc must be in the range"),
        (0x0135, 0x80, 0x000001, "manufacturer_code is not allowed"),
        (0x0135, 0xF0, None, "manufacturer_code is required"),
        (0x0F01, 0x80, None, "manufacturer_code is required"),
        (0x0F01, 0xF0, None, "manufacturer_code is required"),
    ],
)
def test_custom_property_rejects_unsupported_scopes(
    class_code: int,
    epc: int,
    manufacturer_code: int | None,
    message: str,
) -> None:
    """Custom properties reject invalid EPC and manufacturer scopes."""
    entry = {"epc": epc}
    if manufacturer_code is not None:
        entry["manufacturer_code"] = manufacturer_code
    with pytest.raises(ValueError, match=message):
        _generate_definitions._validate_custom_property(class_code, entry)


@pytest.mark.parametrize(
    ("epc", "expected_keys"),
    [
        (0xA4, ("uppermost", "upperCenter", "central", "lowerCenter", "lowermost")),
        (
            0xA5,
            (
                "r",
                "rc",
                "c",
                "lc",
                "l",
                "rc_r",
                "c_r",
                "lc_r",
                "l_r",
                "c_rc",
                "lc_rc",
                "l_rc",
                "lc_c",
                "l_c",
                "l_lc",
                "c_rc_r",
                "lc_rc_r",
                "lc_c_r",
                "lc_c_rc",
                "l_rc_r",
                "l_c_r",
                "l_c_rc",
                "l_lc_r",
                "l_lc_rc",
                "l_lc_c",
                "lc_c_rc_r",
                "l_c_rc_r",
                "l_lc_rc_r",
                "l_lc_c_r",
                "l_lc_c_rc",
                "l_lc_c_rc_r",
            ),
        ),
    ],
)
def test_full_enum_patch_preserves_yaml_order(
    epc: int, expected_keys: tuple[str, ...]
) -> None:
    """A complete enum patch uses the curated YAML value order."""
    assert (
        tuple(value.key for value in _entity(0x0130, epc).enum_values) == expected_keys
    )


# ============================================================================
# Structured value definitions & collection bindings (class 0x0287 branch
# circuit metering arrays)
# ============================================================================


def test_structured_values_do_not_duplicate_scalar_entities() -> None:
    """An EPC is never both a flat EntityDefinition and a structured value.

    Properties fully represented by a scalar EntityDefinition must not also
    get a redundant PropertyValueDefinition tree.
    """
    for class_code, structured in REGISTRY.structured_values.items():
        entity_epcs = {e.epc for e in REGISTRY.entities.get(class_code, ())}
        overlap = entity_epcs & set(structured)
        assert not overlap, (
            f"class 0x{class_code:04X} EPCs both scalar and structured: "
            f"{[hex(e) for e in overlap]}"
        )


def test_0287_channel_count_epcs_are_plain_scalar_entities() -> None:
    """EPC 0xB1/0xB8 (channel counts) are plain sensors, not structured values."""
    entities = {e.epc: e for e in REGISTRY.entities[0x0287]}
    for epc in (0xB1, 0xB8):
        entity = entities[epc]
        assert entity.format == "uint8"
        assert entity.minimum == 1
        assert entity.maximum == 252
        assert entity.unit is None
        assert entity.enum_values == ()
        assert epc not in REGISTRY.structured_values.get(0x0287, {})


def test_0287_array_properties_preserved_as_structured_values() -> None:
    """Every 0x0287 property containing an MRA array is kept as a value tree.

    These EPCs cannot become flat EntityDefinitions (variable-length lists),
    but must not be silently dropped either.
    """
    expected = {0xB3, 0xB5, 0xB7, 0xBA, 0xBC, 0xBE, 0xC3, 0xC4}
    structured = REGISTRY.structured_values[0x0287]
    assert expected <= set(structured)
    for epc in expected:
        from pyhems.definitions import ArrayDefinition, ObjectDefinition

        value_def = structured[epc]
        assert isinstance(value_def, ObjectDefinition)
        assert any(isinstance(f.value, ArrayDefinition) for f in value_def.fields)


def test_0287_collection_bindings_include_range_recovery_metadata() -> None:
    """All 0x0287 collection pairs have range recovery metadata."""
    bindings = {b.result_epc: b for b in REGISTRY.collection_bindings[0x0287]}
    assert set(bindings) == {0xB3, 0xB5, 0xB7, 0xBA, 0xBC, 0xBE}
    assert {
        result_epc: (
            binding.selector_epc,
            binding.count_epc,
            binding.max_range,
        )
        for result_epc, binding in bindings.items()
    } == {
        0xB3: (0xB2, 0xB1, 60),
        0xB5: (0xB4, 0xB1, 60),
        0xB7: (0xB6, 0xB1, 60),
        0xBA: (0xB9, 0xB8, 30),
        0xBC: (0xBB, 0xB8, 60),
        0xBE: (0xBD, 0xB8, 60),
    }
    for binding in bindings.values():
        assert binding.start_path == ("startChannel",)
        assert binding.page_count_path == ("range",)


@pytest.mark.parametrize(
    ("class_code", "epc"),
    [(cc, b.result_epc) for cc, bs in REGISTRY.collection_bindings.items() for b in bs],
)
def test_every_collection_binding_has_a_structured_value(
    class_code: int, epc: int
) -> None:
    """Every curated CollectionBinding's result_epc must have a value tree."""
    assert epc in REGISTRY.structured_values.get(class_code, {})


def _all_value_definitions(
    value_def: PropertyValueDefinition,
) -> Iterator[PropertyValueDefinition]:
    from pyhems.definitions import ArrayDefinition, ObjectDefinition, OneOfDefinition

    yield value_def
    if isinstance(value_def, ObjectDefinition):
        for field in value_def.fields:
            yield from _all_value_definitions(field.value)
    elif isinstance(value_def, ArrayDefinition):
        yield from _all_value_definitions(value_def.item)
    elif isinstance(value_def, OneOfDefinition):
        for option in value_def.options:
            yield from _all_value_definitions(option)


def test_all_structured_values_are_byte_size_consistent() -> None:
    """Every 0x0287 structured value tree decodes without a byte-size mismatch.

    Regression guard: OneOfDefinition options must agree on byte size, and
    Scalar leaves must have a positive declared size.

    Scoped to class 0x0287 (this feature's actual scope) rather than every MRA
    class: a handful of unrelated properties elsewhere (e.g. 0x027C EPC
    0xD1, 0x02A7 EPC 0xD7) use an MRA ``oneOf`` between a full nested
    schedule object and an opaque sentinel of a different total byte
    width — a shape the current fixed-width field model does not resolve.
    Nothing in this change set decodes those properties, so this is a
    known, pre-existing limitation of the generic layer rather than a
    regression.
    """
    from pyhems.codecs import _value_definition_byte_size
    from pyhems.definitions import ArrayDefinition, OneOfDefinition, ScalarDefinition

    for epc, value_def in REGISTRY.structured_values[0x0287].items():
        for node in _all_value_definitions(value_def):
            if isinstance(node, ScalarDefinition):
                assert node.size > 0, (
                    f"class 0x0287 EPC 0x{epc:02X}: ScalarDefinition.size must be > 0"
                )
            elif isinstance(node, OneOfDefinition):
                # Raises ValueError if options disagree on byte size.
                _value_definition_byte_size(node)
            elif isinstance(node, ArrayDefinition):
                assert node.item_size > 0, (
                    f"class 0x0287 EPC 0x{epc:02X}: ArrayDefinition.item_size must be > 0"
                )


if __name__ == "__main__":
    pytest.main([__file__])


def test_mitsubishi_vav_keep_operation_true_is_keep_mode() -> None:
    """EPC 0x8F of the Mitsubishi VAV maps true to keep mode (0x42)."""
    codec = get_codec_for_epc(0x0F02, 0x8F, manufacturer_code=0x000006)

    assert isinstance(codec, BinaryCodec)
    assert (codec.on_edt, codec.off_edt) == (0x42, 0x41)


# Custom boolean definitions whose "true" EDT is not 0x41, keyed by
# (class_code, epc, manufacturer_code, byte_offset). "true" must be the state
# in which the function named by the property is active, so every entry here
# has to be reviewed against the device behavior.
_REVIEWED_CUSTOM_TRUE_EDTS = {
    (0x0135, 0xF1, 0x000005, 1): 0x00,
    # Opposite of the common 0x8F; confirmed on the device in
    # sayurin/pyhems#39.
    (0x0F02, 0x8F, 0x000006, 0): 0x42,
}


def test_custom_boolean_true_edts_are_reviewed() -> None:
    """Custom booleans mapping true to an EDT other than 0x41 are reviewed."""
    custom = _generate_definitions._load_custom_definitions(
        _generate_definitions.CUSTOM_DEFINITIONS_FILE
    )
    true_edts = {}
    for class_code, device in custom["devices"].items():
        for prop in device.get("properties", ()):
            edts = {
                value["key"]: value["edt"]
                for value in prop.get("enum_values", ())
                if "key" in value and "edt" in value
            }
            if set(edts) == {"true", "false"} and edts["true"] != 0x41:
                key = (
                    class_code,
                    prop["epc"],
                    prop.get("manufacturer_code"),
                    prop.get("byte_offset", 0),
                )
                true_edts[key] = edts["true"]

    assert true_edts == _REVIEWED_CUSTOM_TRUE_EDTS


def test_mra_enum_keys_keep_their_spelling() -> None:
    """MRA enum keys are not converted to another naming convention."""
    assert [value.key for value in _entity(0x03B9, 0xB3).enum_values] == ["allStop"]
    edt = bytes([1, 1]) + (0x7FFFFFFE).to_bytes(4, "big")
    page = decode_collection_page(0x0287, 0xB7, edt)
    assert page is not None
    assert page.items == ("noData",)


@pytest.mark.parametrize(
    ("class_code", "epc", "quantity", "value_kind"),
    [
        (0x0130, 0x84, Quantity.POWER, ValueKind.MEASUREMENT),
        (0x0130, 0x85, Quantity.ENERGY, ValueKind.CUMULATIVE),
        (0x026B, 0xCB, Quantity.ENERGY, ValueKind.TOTAL),
        (0x027D, 0xC7, Quantity.ENERGY, None),
        (0x027D, 0xE2, Quantity.STORED_ENERGY, ValueKind.MEASUREMENT),
        (0x027D, 0xE4, Quantity.BATTERY_LEVEL, ValueKind.MEASUREMENT),
        (0x027C, 0xC8, Quantity.GAS_VOLUME, ValueKind.CUMULATIVE),
        (0x0281, 0xE0, Quantity.WATER_VOLUME, ValueKind.CUMULATIVE),
        (0x026B, 0xD8, Quantity.STORED_VOLUME, ValueKind.MEASUREMENT),
        (0x0130, 0xBB, Quantity.TEMPERATURE, ValueKind.MEASUREMENT),
        (0x0130, 0x80, None, None),
    ],
)
def test_numeric_value_semantics(
    class_code: int,
    epc: int,
    quantity: Quantity | None,
    value_kind: ValueKind | None,
) -> None:
    """Quantity and value kind are derived from the unit and the name."""
    entity = _entity(class_code, epc)
    assert entity.quantity is quantity
    assert entity.value_kind is value_kind


@pytest.mark.parametrize(
    ("class_code", "epc", "indication"),
    [
        (0x0130, 0x80, Indication.RUNNING),
        (0x0130, 0x88, Indication.PROBLEM),
        (0x026F, 0xE2, Indication.DOOR),
        (0x0007, 0xB1, Indication.OCCUPANCY),
        (0x0130, 0xB3, None),
    ],
)
def test_boolean_indication(
    class_code: int, epc: int, indication: Indication | None
) -> None:
    """Boolean properties carry the condition their true state indicates."""
    assert _entity(class_code, epc).indication is indication


def test_value_kind_of_angle_is_measurement() -> None:
    """Numeric degree values are measurements regardless of their name."""
    entity = replace(_entity(0x0130, 0x84), name_en="Cumulative angle", unit="degree")
    assert _generate_definitions._derive_value_kind(entity) == ValueKind.MEASUREMENT


@pytest.mark.parametrize(
    ("name_en", "unit", "quantity", "value_kind"),
    [
        ("AC chargeable electric energy", "Wh", Quantity.ENERGY, ValueKind.TOTAL),
        (
            "Cumulative amounts of electric energy",
            "kWh",
            Quantity.ENERGY,
            ValueKind.CUMULATIVE,
        ),
        ("Gas consumption", "m3", Quantity.GAS_VOLUME, ValueKind.TOTAL),
        (
            "Heating value of hot water storage tank",
            "MJ",
            Quantity.ENERGY,
            ValueKind.TOTAL,
        ),
        (
            "Remaining stored electricity 1",
            "Wh",
            Quantity.STORED_ENERGY,
            ValueKind.MEASUREMENT,
        ),
        (
            "Cumulative maximum electric power demand",
            "kW",
            Quantity.POWER,
            ValueKind.MEASUREMENT,
        ),
        ("AC rated electric energy", "Wh", Quantity.ENERGY, None),
        (
            "Measured cumulative amount of electric energy generated",
            "kWh",
            Quantity.ENERGY,
            ValueKind.CUMULATIVE,
        ),
        (
            "Measured instantaneous amount of electricity generated",
            "W",
            Quantity.POWER,
            ValueKind.MEASUREMENT,
        ),
        ("Tank capacity", "L", None, None),
        ("Room temperature", "Celsius", Quantity.TEMPERATURE, ValueKind.MEASUREMENT),
    ],
)
def test_derive_numeric_value_semantics_from_name(
    name_en: str,
    unit: str,
    quantity: Quantity | None,
    value_kind: ValueKind | None,
) -> None:
    """The name rules distinguish totals, counters, measurements and ratings."""
    entity = replace(_entity(0x0130, 0x84), name_en=name_en, unit=unit)
    assert _generate_definitions._derive_quantity(entity) == quantity
    assert _generate_definitions._derive_value_kind(entity) == value_kind
