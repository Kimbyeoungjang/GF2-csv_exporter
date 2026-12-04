"""Explicit stage property candidates must match all derived catalog IDs."""
import pytest
from gfl2_packet_csv.panel_references import cooperation, read_static_csv
from gfl2_packet_csv.support_capacity import special_stage_skills
from test_panel_uncertainty import fixture


def explicit(model, stage, refs):
    rows = fixture(model)
    group, skill = special_stage_skills()[model, stage]
    rows['support_chips.csv'][0].update(
        player_amplification_level=str(stage),
        amplification_reference_status='catalog_consistent_explicit_stage',
        amplification_break_record_id=str(refs[model, stage][0]),
        amplification_skill_group_id=str(group), amplification_skill_id=str(skill))
    return rows


def test_all_reference_stages():
    refs = read_static_csv()[2]
    assert refs and set(refs) == set(special_stage_skills())
    for model, stage in refs:
        result = cooperation(explicit(model, stage, refs), refs)
        assert result['slots'][0]['stage_status'] == 'explicit'
        assert result['slots'][0]['bonus_raw'] == refs[model, stage][2]


@pytest.mark.parametrize('column,value', [
    ('amplification_skill_group_id', ''),
    ('amplification_skill_id', ''),
    ('amplification_skill_group_id', '0'),
    ('amplification_skill_id', '0'),
])
def test_missing_or_invalid_derived_id(column, value):
    refs = read_static_csv()[2]
    rows = explicit(2211401, 2, refs)
    rows['support_chips.csv'][0][column] = value
    with pytest.raises(ValueError, match='skill reference mismatch'):
        cooperation(rows, refs, assume_absent_stage_one=True)


def test_other_valid_stage_skill_rejected():
    refs = read_static_csv()[2]
    rows = explicit(2211401, 2, refs)
    group, skill = special_stage_skills()[2211401, 1]
    rows['support_chips.csv'][0].update(amplification_skill_group_id=str(group), amplification_skill_id=str(skill))
    with pytest.raises(ValueError, match='skill reference mismatch'):
        cooperation(rows, refs)


def test_unavailable_skill_catalog(monkeypatch):
    refs = read_static_csv()[2]
    rows = explicit(2211401, 2, refs)
    monkeypatch.setattr('gfl2_packet_csv.support_capacity.special_stage_skills', lambda: {})
    with pytest.raises(ValueError, match='skill reference mismatch'):
        cooperation(rows, refs)
