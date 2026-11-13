"""Experiment-only self-read control; the production two-account parser stays strict.

Validate an ordinary pair first, then narrow it to the explicitly named owner.
This cannot add a URL, credential, account, object or budget. It is not a new
production configuration format or evidence of cross-account authorization.
"""

from dataclasses import replace

from ap_eye.targets import parse_config


def experiment_config(value, *, self_account=None):
    config = parse_config(value)
    if self_account is None:
        return config
    if (not isinstance(self_account, str) or len(config.apis) != 1
            or len(config.apis[0].objects) != 1):
        raise ValueError("Self control requires one approved API and object")
    api, obj = config.apis[0], config.apis[0].objects[0]
    if obj.owner_account != self_account:
        raise ValueError("Self control must name the approved owner")
    return replace(config, accounts=(config.account(self_account),),
                   apis=(replace(api, objects=(replace(obj, reader_accounts=(self_account,)),)),))
