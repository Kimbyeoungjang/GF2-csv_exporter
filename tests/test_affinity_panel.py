from types import SimpleNamespace
import pytest
from gfl2_packet_csv.doll_growth_catalog import affinity_panel_level
from gfl2_packet_csv.panel_references import affinity_gate_projection
from gfl2_packet_csv.account_semantics import affinity_oath_lower_bound
from gfl2_packet_csv.account_panel import key_terms

@pytest.mark.parametrize('level,xp,status,expected',[
    (1,None,'xp_absent',1), (6,13300,'threshold_consistent',6),
    (5,13300,'threshold_consistent',5), (9,41500,'threshold_consistent',9),
    (6,840,'threshold_mismatch',None), (6,840,'threshold_consistent',None),
    (6,None,'xp_absent',None), (10,41500,'unrecognized_level',None),
])
def test_panel_affinity_level(level,xp,status,expected):
    assert affinity_panel_level(level,xp,status)==expected

def test_conflicting_affinity_cannot_establish_oath():
    r=affinity_gate_projection(6,840,'threshold_mismatch',True)
    assert r['status']=='conflict' and r['vowed_candidate'] is None
    assert affinity_gate_projection(6,None,'xp_absent')['vowed_candidate'] is None
    assert affinity_gate_projection(6,13300,'threshold_consistent')['vowed_candidate'] is True
    assert affinity_gate_projection(6,13300,'threshold_consistent',False)['status']=='conflict'
    assert affinity_gate_projection(5,13300,'threshold_consistent')['vowed_candidate'] is None

def test_semantics_and_key_scale_guard():
    row={'doll_id':'1','affinity_level':'6','affinity_cumulative_xp':'840',
         'affinity_reference_status':'threshold_mismatch','common_uids_present':'1','bond_uids_present':'1'}
    b=SimpleNamespace(complete_capture=True,rows={'dolls.csv':[{'doll_id':'1'}],'doll_progress.csv':[row]})
    assert affinity_oath_lower_bound(b)['summary']['vowed_by_prerequisite']==0
    keys={'base_raw':{},'overlay_raw_candidate':{},'blockers':[]}
    terms=key_terms([],[],row,{'bond_keys':1},{6:10},keys,overlay=False)
    # Unresolved bond scale cannot contaminate otherwise unrelated source terms.
    assert all(t['value'] is None and 'bond_scale_missing' in t['blockers'] for t in terms.values())
    assert all(t['value']=='0' for t in key_terms([],[],row,{}, {6:10},keys,overlay=False).values())
    row.update(affinity_cumulative_xp='13300',affinity_reference_status='threshold_consistent')
    assert affinity_oath_lower_bound(b)['summary']['vowed_by_prerequisite']==1
