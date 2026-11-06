# L2 variant "L2+share" (designed AFTER seeing the shared-case results; not a blind test)

Base rule `L2-RULE.md` (19998a53...) stays as is. This variant adds one step.

## Why

On the frozen rule, SH-01/02 (routine list) and SH-06/07 (public template
structure) were false positives: alice's public template is readable by others by design.
L2 only knows "who created it", not "did the owner share it".

## Change (one step, before the base verdict)

Per-app sharing config (L1-type information, written by a person per app):

    wger: endpoint `routine`, field `is_public`   (wger clears is_public unless is_template; routine.py:157-160)

For every ledger entry whose endpoint is in the config, read the object as its
OWNER (`GET /api/v2/routine/{id}/`). If the field is true, mark the entry `shared`.

- List path: shared entries are not counted as foreign ids.
- Detail action path `/X/{id}/<action>/`: if X/{id} is shared, verdict NORMAL ("shared by design").
- Everything else: base rule unchanged.

Not changed on purpose (HOLD stays HOLD): plain detail `/X/{id}/` (base rule reads it as a list),
alias endpoints with no ledger (`public-templates`, `templates`). Those would need path-shape
and alias rules, which is a separate change.

Cost: the config is policy information. It has to be written per app by someone who reads
the code or docs, the same kind of input as the Memos owner_field/visibility table.
