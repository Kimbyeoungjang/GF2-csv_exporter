import pytest
from gfl2_packet_csv import reference_sync as sync


def test_local_explicit_never_fetches_or_changes_online_cache(tmp_path):
    seed = sync.SEED_INDEX
    online = tmp_path/'reference_data'; online.mkdir()
    (online/'active.json').write_text('untouched')
    def no_network(*args):
        pytest.fail('network attempted for explicit local pack')
    result = sync.refresh(tmp_path, get=no_network, local_index=seed)
    assert result.status == 'developer-local'
    assert 'reference_test_data' in result.index.parts
    assert (online/'active.json').read_text() == 'untouched'
    assert sync._validate(result.index).sha256 == result.identity


def test_invalid_local_does_not_fallback(tmp_path):
    with pytest.raises(OSError):
        sync.refresh(tmp_path, local_index=tmp_path/'missing.json', get=lambda *args:pytest.fail('network attempted'))
    assert not (tmp_path/'reference_data').exists()
