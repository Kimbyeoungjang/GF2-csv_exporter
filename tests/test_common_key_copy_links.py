import pytest
from gfl2_packet_csv.common_key_copy_links import observe_field6, validate_rows, project
from gfl2_packet_csv.collector import PacketCollector, COMMON_KEYS

@pytest.mark.parametrize('fields,expected', [
    ([],('field_absent',())),
    ([(6,2,b'\x02')],('observed',(2,))),
    ([(6,2,b'\x02\x03')],('observed',(2,3))),
    ([(6,0,2)],('unrecognized',())),
    ([(6,2,b'\x80')],('unrecognized',())),
    ([(6,2,b'\x00')],('unrecognized',())),
    ([(6,2,b'\x02\x02')],('unrecognized',())),
    ([(6,2,b'\x01\x02\x03\x04')],('unrecognized',())),
    ([(6,2,b'\x02'),(6,2,b'\x03')],('unrecognized',())),
])
def test_observation(fields,expected):
    assert observe_field6(fields)==expected

def test_collector_repeat_and_rollback(tmp_path):
    # Small synthetic model IDs; no personal packet contents.
    def record(uid, suffix=b''):
        data=bytes([8,uid,16,1])+suffix
        return bytes([10,len(data)])+data
    c=PacketCollector(tmp_path)
    data=record(1,b'\x32\x01\x02')+record(2)
    c.handle_payload(COMMON_KEYS,data)
    assert c.common_keys[1]['copy_observation']==('observed',(2,))
    c.handle_payload(COMMON_KEYS,data)
    assert c.common_keys[1]['copy_observation']==('observed',(2,))
    c.handle_payload(COMMON_KEYS,record(1)+b'\x0a\x04\x08')
    assert c.common_keys[1]['copy_observation']==('observed',(2,))
    c.handle_payload(COMMON_KEYS,record(1))
    assert c.common_keys[1]['copy_observation']==('unrecognized',())


@pytest.fixture
def inventory():
    return {1:{'key_id':10,'copy_observation':('observed',(2,))},2:{'key_id':10,'copy_observation':('field_absent',())}}

def test_projection(inventory):
    rows=project(inventory,True)
    keys=[{'uid':str(k),'key_id':str(v['key_id'])} for k,v in inventory.items()]
    result=validate_rows(rows,keys)
    assert result['1']['observed_copy_count']==1
    assert result['2']['original_uid']=='1'
    assert result['2']['observed_copy_count'] is None
    assert all(r['field6_status']=='unrecognized' for r in project(inventory,False))
    inventory[2]['key_id']=11
    assert project(inventory,True)[0]['field6_status']=='unrecognized'

@pytest.mark.parametrize('state,refs', [('observed','3'),('observed','1'),('observed','2 2'),('field_absent','2'),('observed','')])
def test_invalid_links(inventory,state,refs):
    rows=project(inventory,True)
    rows[0].update(field6_status=state,copy_uids=refs)
    keys=[{'uid':str(k),'key_id':str(v['key_id'])} for k,v in inventory.items()]
    with pytest.raises(ValueError): validate_rows(rows,keys)

def test_cycle_missing(inventory):
    rows=project(inventory,True)
    keys=[{'uid':str(k),'key_id':str(v['key_id'])} for k,v in inventory.items()]
    with pytest.raises(ValueError): validate_rows(rows[:1],keys)
    rows[1].update(field6_status='observed',copy_uids='1')
    with pytest.raises(ValueError): validate_rows(rows,keys)
