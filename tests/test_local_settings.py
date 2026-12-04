import pytest
from gfl2_packet_csv.local_reference_settings import LocalReferenceSettings
from gfl2_packet_csv.panel_references import cooperation, read_static_csv
from test_panel_uncertainty import fixture


def test_persistent_roundtrip(tmp_path):
    path = tmp_path / '한글 경로' / 'manifest.json'
    original = LocalReferenceSettings(True, str(path))
    reloaded = LocalReferenceSettings.decode(original.encode())
    assert reloaded == original
    assert reloaded.active_index == path
    assert LocalReferenceSettings.decode(LocalReferenceSettings(False, str(path)).encode()).active_index is None
    assert LocalReferenceSettings.decode('').active_index is None


@pytest.mark.parametrize('raw', ['bad', '{}', '{"enabled":"false","path":"x"}', '{"enabled":true,"path":3}'])
def test_invalid_settings(raw):
    with pytest.raises(ValueError):
        LocalReferenceSettings.decode(raw)


def test_active_empty_path_rejected():
    with pytest.raises(ValueError):
        LocalReferenceSettings(True, '').active_index


def test_sight_observed_endpoints():
    refs = read_static_csv()[2]
    rows = fixture(2211404)
    result = cooperation(rows, refs, allow_corroborated_stage_one=True, allow_stage_invariant=True)
    assert result['slots'][0]['stage'] == 1
    assert result['slots'][0]['extra_raw'] == {301:75}
    altered = dict(refs)
    altered[2211404,3] = refs[2211404,2]
    assert cooperation(rows, altered, allow_corroborated_stage_one=True, allow_stage_invariant=True)['slots'][0]['stage'] is None


def test_physical_food_first_stage_evidence_scoped():
    from gfl2_packet_csv.panel_references import packed_food_candidate, element_food_projection
    from gfl2_packet_csv.reference_data import current, Snapshot, use_snapshot
    food = read_static_csv()[1]
    state = packed_food_candidate(food, 13 << 56)
    ref = (0, 'absent_zero_candidate')
    result = element_food_projection(food, state, ref, model_id=1066)
    assert result['stage_candidate'] == 1 and result['property_raw_candidate'] == {39: 10}
    assert result['display_bonus_pp_candidate'] == '1'
    assert result['unit_status'] == 'screen_corroborated_first_stage'
    for model in (1065, None):
        assert element_food_projection(food, state, ref, model_id=model)['unit_status'] == 'unverified'
    for xp in (4, 25, 50):
        assert element_food_projection(food, packed_food_candidate(food, xp << 56), ref, model_id=1066)['unit_status'] == 'unverified'
    with use_snapshot(Snapshot(current().data, '0'*64)):
        assert element_food_projection(food, state, ref, model_id=1066)['unit_status'] == 'unverified'
