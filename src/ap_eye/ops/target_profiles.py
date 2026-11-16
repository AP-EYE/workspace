"""Read an operator-registered target manifest without exposing credentials."""
import os
from pathlib import Path

from ap_eye.targets import load_config


def registered_targets() -> list[dict]:
    path = os.environ.get('AP_EYE_TARGET_PROFILE')
    if not path:
        return []
    config = load_config(Path(path))
    return [{'id': config.name, 'name': config.name, 'base_url': config.base_url,
             'allow_paths': list(dict.fromkeys(a.path for a in config.apis)),
             'accounts': [{'name': a.name, 'principal': a.principal,
                           'auth': {'type': a.auth_type, 'env': a.auth_env},
                           'configured': bool(os.environ.get(a.auth_env))} for a in config.accounts],
             'response': {'items': config.apis[0].items_pointer, 'id': config.apis[0].id_pointer,
                          'owner': config.apis[0].owner_pointer}}]
