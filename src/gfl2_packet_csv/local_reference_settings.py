"""User-local settings, separate from backup and diagnostic outputs."""
from dataclasses import dataclass
import json
from pathlib import Path

KEY = 'developer/local_reference'

@dataclass(frozen=True)
class LocalReferenceSettings:
    enabled: bool = False
    path: str = ''

    @property
    def active_index(self):
        if not self.enabled:
            return None
        if not self.path:
            raise ValueError('local reference path missing')
        return Path(self.path)

    def encode(self):
        return json.dumps({'enabled': self.enabled, 'path': self.path}, ensure_ascii=False)

    @classmethod
    def decode(cls, value):
        if not value:
            return cls()
        data = json.loads(value)
        if not isinstance(data, dict) or type(data.get('enabled')) is not bool or not isinstance(data.get('path'), str):
            raise ValueError('invalid local reference settings')
        return cls(data['enabled'], data['path'])
