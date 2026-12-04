"""Readiness must not get ahead of final cross-reference validation."""
from gfl2_packet_csv.account_export_scope import DEFAULT_EXPORT_TYPES
from gfl2_packet_csv.collector import PacketCollector
from gfl2_packet_csv.lifecycle import LoginSyncState


def support_collector(tmp_path):
    c = PacketCollector(tmp_path)
    c.payload_counts.update({22044: 1, 22062: 1})
    c.extension.status.update(support_formations='observed', support_chips='observed')
    c.extension.chunks.update(support_formations={'formations': [
        {'frames': {'1': {'slots': ['123', None]}}, 'special_slots': ['456']}
    ]}, support_chips={'normal': {}, 'special': {}})
    return c


def test_support_reference_mismatch_blocks_readiness(tmp_path):
    c = support_collector(tmp_path)
    counts, ready = c.capture_readiness()
    assert counts[22044] == 1 and 22044 not in ready and 22062 in ready
    assert c.extension.status['support_formations'] == 'observed'
    assert c.extension.document()['status']['support_formations'] == 'reference_mismatch'
    c.extension.chunks['support_chips']['normal']['123'] = {}
    assert 22044 not in c.capture_readiness()[1]
    c.extension.chunks['support_chips']['special']['456'] = {}
    assert 22044 in c.capture_readiness()[1]


def test_doll_core_mismatch_blocks_readiness(tmp_path):
    c = PacketCollector(tmp_path)
    c.payload_counts[11101] = 1
    c.core_success_types.add(11101)
    c.dolls[1] = {}
    c.extension.status['dolls'] = 'observed'
    c.extension.chunks['dolls'] = {'rows': {'2': {}}}
    assert 11101 not in c.capture_readiness()[1]
    c.extension.chunks['dolls']['rows'] = {'1': {}}
    assert 11101 in c.capture_readiness()[1]


def test_remolding_reference_mismatch_blocks_readiness(tmp_path):
    c = PacketCollector(tmp_path)
    c.payload_counts.update({11101: 1, 11163: 1})
    c.core_success_types.update({11101, 11163})
    c.dolls[1] = {}
    c.extension.status.update(dolls='observed', remoldings='observed')
    c.extension.chunks.update(dolls={'rows': {'1': {'core': {'remolding_slots': ['77']}}}}, remoldings={})
    assert 11101 not in c.capture_readiness()[1]
    c.remoldings['77'] = {}
    c.extension.chunks['remoldings']['77'] = {}
    assert 11101 in c.capture_readiness()[1]


def test_cross_domain_mismatch_blocks_auto_stop(tmp_path):
    c = support_collector(tmp_path)
    lifecycle = LoginSyncState(required_types=DEFAULT_EXPORT_TYPES, optional_types=frozenset(), wait_for_optional=True)
    counts = dict.fromkeys(DEFAULT_EXPORT_TYPES, 1)
    ready = (DEFAULT_EXPORT_TYPES - {22044, 22062}) | c.capture_readiness()[1]
    assert lifecycle.observe(counts, 0, ready_types=ready) is None
    assert lifecycle.observe(counts, 6, ready_types=ready) is None
    assert lifecycle.observe(counts, 60, ready_types=ready) == 'login_incomplete'
    assert lifecycle.missing_types == (22044,)
