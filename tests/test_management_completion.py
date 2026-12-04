import pytest
from gfl2_packet_csv.account_export_scope import DEFAULT_EXPORT_TYPES, MANAGEMENT_TYPE, account_packet_coverage
from gfl2_packet_csv.collector import PacketCollector
from gfl2_packet_csv.lifecycle import LoginSyncState
from gfl2_packet_csv.activity_log import safe_activity_text


def management(level):
    return bytes([10, 2, 8, level])


def test_management_observation(tmp_path):
    c = PacketCollector(tmp_path)
    assert MANAGEMENT_TYPE not in c.capture_readiness()[1]
    c.handle_payload(MANAGEMENT_TYPE, management(36))
    assert MANAGEMENT_TYPE in c.capture_readiness()[1]
    c.handle_payload(MANAGEMENT_TYPE, management(36))
    assert MANAGEMENT_TYPE in c.capture_readiness()[1]
    c.handle_payload(MANAGEMENT_TYPE, management(35))
    assert MANAGEMENT_TYPE not in c.capture_readiness()[1]
    assert c.decode_errors[MANAGEMENT_TYPE] == 1


@pytest.mark.parametrize('raw', [b'', b'\x0a\x01\x08', management(0), management(37)])
def test_invalid_management(tmp_path, raw):
    c = PacketCollector(tmp_path)
    c.handle_payload(MANAGEMENT_TYPE, raw)
    counts, ready = c.capture_readiness()
    assert counts[MANAGEMENT_TYPE] == 1 and MANAGEMENT_TYPE not in ready
    assert c.decode_errors[MANAGEMENT_TYPE] == 1


def lifecycle():
    return LoginSyncState(required_types=DEFAULT_EXPORT_TYPES, optional_types=frozenset(), wait_for_optional=True)


def test_missing_management_stops_as_incomplete():
    s = lifecycle(); ready = DEFAULT_EXPORT_TYPES - {MANAGEMENT_TYPE}
    counts = dict.fromkeys(ready, 1)
    assert s.observe(counts, 0, ready_types=ready) is None
    assert s.observe(counts, 10, ready_types=ready) is None
    assert s.observe(counts, 60, ready_types=ready) == 'login_incomplete'
    assert s.missing_types == (MANAGEMENT_TYPE,)


def test_delayed_management_resets_quiet_period():
    s = lifecycle(); ready = DEFAULT_EXPORT_TYPES - {MANAGEMENT_TYPE}
    counts = dict.fromkeys(ready, 1)
    s.observe(counts, 0, ready_types=ready)
    counts[MANAGEMENT_TYPE] = 1
    assert s.observe(counts, 10, ready_types=DEFAULT_EXPORT_TYPES) is None
    assert s.observe(counts, 14, ready_types=DEFAULT_EXPORT_TYPES) is None
    assert s.observe(counts, 15, ready_types=DEFAULT_EXPORT_TYPES) == 'login_complete'


def test_late_conflict_revokes_ready():
    s = lifecycle(); counts = dict.fromkeys(DEFAULT_EXPORT_TYPES, 1)
    s.observe(counts, 0, ready_types=DEFAULT_EXPORT_TYPES)
    counts[MANAGEMENT_TYPE] += 1
    ready = DEFAULT_EXPORT_TYPES - {MANAGEMENT_TYPE}
    assert s.observe(counts, 4, ready_types=ready) is None
    assert s.observe(counts, 60, ready_types=ready) == 'login_incomplete'


def test_scope_and_privacy():
    c = account_packet_coverage({}, {}, set(), {})
    assert c['schema_version'] == 2 and c['default_packet_type_count'] == 13
    assert set(c['required_for_auto_stop']) == DEFAULT_EXPORT_TYPES
    assert not c['all_13_decoded_without_error']
    assert safe_activity_text('[수집] 관리실 데이터 수신 · 13/13종\n[오류] SYNTHETIC_SECRET') == '[수집] 관리실 데이터 수신 · 13/13종\n[오류] 세부 내용 생략\n'
