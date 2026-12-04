from copy import deepcopy
import pytest
from gfl2_packet_csv.panel_references import cooperation, read_static_csv, packed_food_candidate, basic_food_state_scenario
from gfl2_packet_csv.reference_data import Snapshot, current, use_snapshot


def fixture(model=2211401):
    return {'support_settings.csv':[{'selected_position_raw':'1'}],
            'support_formations.csv':[{'position':'1','special_slots_present':'1'}],
            'support_chips.csv':[{'kind':'special','uid':'10','model_id':str(model),'model_reference_status':'catalog_consistent','player_amplification_level':'','amplification_reference_status':'field_absent','amplification_break_record_id':'','amplification_skill_group_id':'','amplification_skill_id':''}],
            'support_special_slots.csv':[{'formation_position':'1','slot_position':'1','uid':'10'}]}

@pytest.mark.parametrize('model,basis',[(2211401,'controlled_transition_first_stage_candidate'),(2211506,'screen_matched_first_stage_candidate')])
def test_model_scoped(model,basis):
    rows=fixture(model); before=deepcopy(rows); refs=read_static_csv()[2]
    result=cooperation(rows,refs,allow_corroborated_stage_one=True,allow_stage_invariant=True)
    assert result['slots'][0]['stage_status']==basis
    assert result['bonus_pp']==['5/2']*3
    assert rows==before
    with use_snapshot(Snapshot(current().data,'0'*64)):
        result=cooperation(rows,refs,allow_corroborated_stage_one=True,allow_stage_invariant=True)
        assert result['slots'][0]['stage'] is None
    changed=dict(refs); changed[model,2]=(0,0,(99,99,99,0),())
    assert cooperation(rows,changed,allow_corroborated_stage_one=True,allow_stage_invariant=True)['slots'][0]['stage'] is None


def test_other_model_unknown_and_invariant():
    refs=read_static_csv()[2]; model=next(m for m,k in refs if m not in (2211401,2211506) and len({refs[m,i][2][0] for i in range(1,7)})>1)
    rows=fixture(model)
    r=cooperation(rows,refs,allow_corroborated_stage_one=True,allow_stage_invariant=True)
    assert r['slots'][0]['stage'] is None and r['bonus_pp'][0] is None and r['property_new_raw'] is None
    assert cooperation(rows,refs,assume_absent_stage_one=True)['slots'][0]['stage_status']=='absent_first_stage_candidate'
    with pytest.raises(ValueError):cooperation(rows,refs)


def test_explicit_and_conflicting_stage():
    rows=fixture(); refs=read_static_csv()[2]; chip=rows['support_chips.csv'][0]
    chip['amplification_break_record_id']='999'
    with pytest.raises(ValueError):cooperation(rows,refs,allow_corroborated_stage_one=True,allow_stage_invariant=True)
    chip.update(player_amplification_level='2',amplification_reference_status='catalog_consistent_explicit_stage',amplification_break_record_id='218', amplification_skill_group_id='101', amplification_skill_id='53000132')
    r=cooperation(rows,refs,allow_corroborated_stage_one=True)
    assert r['slots'][0]['stage']==2 and r['bonus_pp']==['13/5']*3


def test_food_absence_and_observed_zero_separate():
    food=read_static_csv()[1]
    absent=packed_food_candidate(food,None); zero=packed_food_candidate(food,0); observed=packed_food_candidate(food,20)
    assert absent['status']=='field_absent' and absent['attack_stage'] is None
    assert zero['status']=='partial_byte_layout_candidate' and zero['attack_stage']==0
    assert observed['attack_stage']==1
    assert basic_food_state_scenario(absent)==(0,0,0)
    absent['status']='unavailable'
    assert basic_food_state_scenario(absent) is None
