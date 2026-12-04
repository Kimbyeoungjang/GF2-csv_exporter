"""V36 manifest-bound copy link observations. No inference from omitted fields."""
import re
FILE = 'common_key_copy_links.csv'
HEADERS = ['uid', 'field6_status', 'copy_uids']

def _uid(value):
    if not isinstance(value, str) or not re.fullmatch(r'[1-9][0-9]{0,19}', value) or int(value) > 2**64-1:
        raise ValueError('invalid inventory UID')
    return value

def validate_rows(rows, common_keys):
    keys = {}
    for row in common_keys:
        uid, model = _uid(row['uid']), _uid(row['key_id'])
        if uid in keys: raise ValueError('duplicate inventory UID')
        keys[uid] = model
    children, parents, status = {}, {}, {}
    for row in rows:
        if set(row) != set(HEADERS): raise ValueError('invalid copy observation shape')
        uid = _uid(row['uid']); state = row['field6_status']; raw = row['copy_uids']
        if uid not in keys or uid in status: raise ValueError('invalid copy observation coverage')
        if state not in ('field_absent', 'observed', 'unrecognized'): raise ValueError('invalid copy observation status')
        if not isinstance(raw, str) or len(raw)>62: raise ValueError('invalid copy UID list')
        refs = raw.split(' ') if raw else []
        if len(refs)>3 or bool(refs)!=(state=='observed'): raise ValueError('invalid copy UID list')
        status[uid]=state; children[uid]=[]
        for ref in refs:
            ref=_uid(ref)
            if ref==uid or ref not in keys or keys[ref]!=keys[uid] or ref in parents:
                raise ValueError('copy-link identity conflict')
            parents[ref]=uid; children[uid].append(ref)
    if set(status)!=set(keys): raise ValueError('missing copy observations')
    resolved=set()
    for uid in parents:
        path=set(); cur=uid
        while cur in parents and cur not in resolved:
            if cur in path: raise ValueError('copy-link cycle')
            path.add(cur); cur=parents[cur]
        resolved.update(path)
    return {uid:{'field6_status':status[uid], 'observed_copy_count':len(children[uid]) if status[uid]=='observed' else None,
                 'linked_as_copy':uid in parents, 'original_uid':parents.get(uid)} for uid in keys}

def from_bundle(bundle):
    if FILE not in bundle.rows: return None
    return validate_rows(bundle.rows[FILE], bundle.rows['common_keys.csv'])

def observe_field6(fields):
    """Only the observed packed-varint wire shape; never retain opaque bytes."""
    from .wire_probe import _varint, WireDecodeError
    values = [(w, v) for n, w, v in fields if n == 6]
    if not values:
        return ('field_absent', ())
    if len(values) != 1 or values[0][0] != 2:
        return ('unrecognized', ())
    raw = values[0][1]
    if not 1 <= len(raw) <= 30:
        return ('unrecognized', ())
    refs = []
    try:
        offset = 0
        while offset < len(raw):
            value, offset = _varint(raw, offset)
            if not value or value in refs or len(refs) >= 3:
                return ('unrecognized', ())
            refs.append(value)
    except WireDecodeError:
        return ('unrecognized', ())
    return ('observed', tuple(refs))

def project(inventory, available):
    keys=[{'uid':str(uid), 'key_id':str(row['key_id'])} for uid,row in sorted(inventory.items())]
    rows=[]
    for uid,row in sorted(inventory.items()):
        state, refs=row.get('copy_observation', ('unrecognized', ())) if available else ('unrecognized', ())
        rows.append({'uid':str(uid),'field6_status':state,'copy_uids':' '.join(map(str,refs))})
    try: validate_rows(rows, keys)
    except ValueError:
        # A dangling or conflicting reference is not a verified inventory link.
        # Keep the inventory usable, but do not publish any questionable graph.
        rows=[dict(row,field6_status='unrecognized',copy_uids='') if row['field6_status']=='observed' else row for row in rows]
        validate_rows(rows,keys)
    return rows
