import pytest
from gfl2_packet_csv.account_panel import core_panel_terms
from gfl2_packet_csv.doll_growth_catalog import core_models
from gfl2_packet_csv import account_panel
from gfl2_packet_csv.reference_data import baseline
from types import SimpleNamespace

P={'core_present':'0','core_model_id':'','core_level':'','core_slots_present':'0','core_model_reference_status':'message_absent'}
@pytest.mark.parametrize('level',[1,40,54])
def test_locked_core(level):
    result=core_panel_terms(next(iter(core_models())),P,{},doll_level=level)
    assert all(t['value']=='0' and t['basis']=='core_locked_below_level55_screen_candidate' for t in result)
@pytest.mark.parametrize('level',[0,55,60,None,'40'])
def test_unconfirmed_absence(level):
    assert all(t['value'] is None for t in core_panel_terms(next(iter(core_models())),P,{},doll_level=level))
def test_future_snapshot_no_gate(monkeypatch):
    monkeypatch.setattr(account_panel,'current',lambda:SimpleNamespace(sha256='f'*64))
    assert all(t['value'] is None for t in core_panel_terms(next(iter(core_models())),P,{},doll_level=40))
def test_contradictory_slots():
    assert all(t['value'] is None for t in core_panel_terms(next(iter(core_models())),dict(P,core_slots_present='1'),{},doll_level=40))
