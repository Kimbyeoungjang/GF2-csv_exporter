from copy import deepcopy
import pytest
from gfl2_packet_csv.panel_references import read_static_csv, packed_food_slots, basic_food_evidence
from gfl2_packet_csv.reference_data import Snapshot, current, use_snapshot

@pytest.mark.parametrize('name,value', [('defense',5),('hp',10)])
def test_exact_observation_only(name,value):
    food=read_static_csv()[1]
    state=packed_food_slots(food,50,12,12,True,False,element_xp=13)
    assert basic_food_evidence(food,state,name,1066,value)=='screen_corroborated_first_stage_candidate'
    assert basic_food_evidence(food,state,name,1067,value) is None
    assert basic_food_evidence(food,state,name,1066,value+1) is None
    for update in ({name+'_xp':11},{name+'_stage':2},{'unmapped_nonzero':True},{'status':'field_absent'},{'status':'unavailable'}):
        assert basic_food_evidence(food,{**state,**update},name,1066,value) is None
    assert basic_food_evidence(food,None,name,1066,value) is None

@pytest.mark.parametrize('name,group,field,value',[('defense',1,5,5),('hp',2,3,10)])
def test_changed_reference_cannot_inherit_evidence(name,group,field,value):
    food=read_static_csv()[1]
    state=packed_food_slots(food,50,12,12,False,False,element_xp=0)
    changed=deepcopy(food)
    for r in changed:
        if r[1:4]==(1,group,1):r[-1][field]+=1
    assert basic_food_evidence(changed,state,name,1066,value) is None

def test_unknown_pack_cannot_inherit_evidence():
    food=read_static_csv()[1]
    state=packed_food_slots(food,50,12,12,False,False,element_xp=0)
    with use_snapshot(Snapshot(current().data,'0'*64)):
        assert basic_food_evidence(food,state,'defense',1066,5) is None
