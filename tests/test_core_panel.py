from fractions import Fraction
import pytest
from gfl2_packet_csv.account_panel import core_panel_terms
from gfl2_packet_csv.doll_growth_catalog import core_models
from gfl2_packet_csv.panel_references import read_static_csv
from gfl2_packet_csv import weapon_property_catalog as wp


def observed(did, level=1):
    return {'core_present':'1','core_level':str(level),'core_model_id':str(core_models()[did]),'core_slots_present':'1','core_model_reference_status':'catalog_consistent'}


def test_distinct_growth_factors(monkeypatch):
    did=next(iter(core_models())); model=core_models()[did]
    monkeypatch.setattr(wp,'level_reference',lambda _: (1100,1200,1300))
    result=core_panel_terms(did,observed(did),{model:(10,20,30)})
    assert [Fraction(t['value']) for t in result]==[11,26,36]


def test_real_reference_all_models():
    cores=read_static_csv()[-1][2]
    assert len(core_models())==67
    for did,model in core_models().items():
        for level in (1,30,60):
            values=core_panel_terms(did,observed(did,level),cores)
            assert [Fraction(t['value']) for t in values]==[Fraction(v*wp.level_reference(level)[0],1000) for v in cores[model]]


@pytest.mark.parametrize('changes,reason',[
    ({'core_model_reference_status':'doll_model_mismatch'},'core_model_reference_unverified'),
    ({'core_model_id':str(list(core_models().values())[1])},'core_model_reference_unverified'),
    ({'core_level':'61'},'core_growth_reference_unavailable'),
    ({'core_level':''},'core_growth_reference_unavailable'),
])
def test_invalid_core(changes,reason):
    did=next(iter(core_models())); p=observed(did); p.update(changes)
    for t in core_panel_terms(did,p,read_static_csv()[-1][2],scenario=True):
        assert t['value'] is None and reason in t['blockers']


def test_absence_separate_from_zero():
    did=next(iter(core_models())); p={'core_present':'0','core_model_id':'','core_level':'','core_slots_present':'0','core_model_reference_status':'message_absent'}
    assert all(t['value'] is None and t['blockers']==['core_message_absent'] for t in core_panel_terms(did,p,{}))
    assert all(t['value']=='0' and t['basis']=='core_message_absent_zero_hypothesis' for t in core_panel_terms(did,p,{},scenario=True))
    p['core_slots_present']='1'
    assert all(t['value'] is None for t in core_panel_terms(did,p,{},scenario=True))
