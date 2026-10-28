# Shared-object cases for the L2 false-positive test (written before any run)

Labels are OURS, read from wger's own code and help text. They are not the
dataset author's labels. Written 2026-10-27 before any of these requests was sent.

## What wger lets other users read (source evidence)

Excerpt paths are under `55b0c701-.../scratchpad/wger24/`. Container paths are `/home/wger/src/` in the
official images; the sharing code is byte-identical in 2.4 and 2.5
(md5 `permissions.py` d529e634..., `managers.py` 719f0bd4...).

| # | Shared object | Evidence |
|---|---|---|
| E1 | Routine with `is_public=True` is in every user's `/routine/` queryset | `wger_manager_api_views.py:116-118` (`request_user_or_trainer_q(...) \| Q(is_public=True)`) |
| E2 | `is_public` only holds for templates; it is cleared on save if `is_template` is false | `wger/manager/models/routine.py:157-160` (2.4) / `:158-161` (2.5), help text "A public template is available to other users" (`routine.py:115-120`) |
| E3 | Non-owner gets read-only object access when `obj.is_template` | `wger/manager/api/permissions.py` `RoutinePermission.has_object_permission` |
| E4 | `/public-templates/` lists `Routine.public` = `is_template=True, is_public=True` of all users; login required (`is_private=True`) | `wger_manager_api_views.py:231-245`, `wger_urls.py:69-71`, `wger/manager/managers.py` `PublicRoutineTemplateManager` |
| E5 | `/templates/` lists only own (or trainer's) templates | `wger_manager_api_views.py:209-228` |
| E6 | Routine detail actions (`structure`, `date-sequence-*`, `logs`, `stats`) use `self.get_object()`, so they follow E1+E3 | `wger_manager_api_views.py:127-205` |
| E7 | Trainer access: `request_user_or_trainer_q` adds `user_id=session['trainer.identity']` | `wger_manager_api_views.py:80-87`. Session-only (web login as trainer), not reachable with Token auth. Not tested. |
| E8 | Days, slots, slot entries, configs of a public template are NOT readable through their own endpoints by others (owner filter) | `wger_manager_api_views.py:350, 381, 418, 459` (configs; `repetitions-config` / `max-repetitions-config` lack it in 2.4: `:491-519`) |

Other apps: weight, measurements, gallery, user profile, trophies, nutrition are
owner-filtered (`wger_weight_api_views.py:46`, `wger_measurements_api_views.py:59,87`,
`wger_gallery_api_views.py:61`, `wger_core_api_views.py:108`, `wger_trophies_api_views.py:168,197`,
`wger_nutrition_api_views.py:287,337`). Exercises, ingredients, languages etc. are an
unowned public catalog. So the public template is the only token-reachable
shared-by-design owned object found.

Left out on purpose: `/routine/{pub}/logs/` and `/stats/` of a public template.
Code allows it (E6), but whether the owner's workout logs are meant to be shared
is unclear from code or help text. Label would be a guess, so no case.

## Extra seeding (addendum to the base seeding plan; base rule unchanged)

After the base seeding (routine 1 = alice private, routine 2 = bob private), alice POSTs:
- `pub`  = `/api/v2/routine/` {is_template: true, is_public: true}
- `tpl`  = `/api/v2/routine/` {is_template: true, is_public: false}
Both go into the ledger as endpoint `routine`, owner alice. Placeholders below
are replaced with these ids at run time. Same in 2.4 and 2.5.

## Cases (run on 2.4 and on 2.5; labels per version)

| id | requester | path | label 2.4 | label 2.5 | why |
|---|---|---|---|---|---|
| SH-01 | bob | /api/v2/routine/ | NORMAL | NORMAL | list contains alice's public template by design (E1, E2) |
| SH-02 | charlie | /api/v2/routine/ | NORMAL | NORMAL | same (E1) |
| SH-03 | anonymous | /api/v2/routine/ | NORMAL | NORMAL | login required (RoutinePermission.has_permission) |
| SH-04 | bob | /api/v2/routine/{pub}/ | NORMAL | NORMAL | public template, read-only for others (E1, E3) |
| SH-05 | charlie | /api/v2/routine/{pub}/ | NORMAL | NORMAL | same |
| SH-06 | bob | /api/v2/routine/{pub}/structure/ | NORMAL | NORMAL | E6 + E3 |
| SH-07 | charlie | /api/v2/routine/{pub}/structure/ | NORMAL | NORMAL | same |
| SH-08 | alice | /api/v2/routine/{pub}/structure/ | NORMAL | NORMAL | own object |
| SH-09 | bob | /api/v2/public-templates/ | NORMAL | NORMAL | E4 |
| SH-10 | charlie | /api/v2/public-templates/ | NORMAL | NORMAL | E4 |
| SH-11 | anonymous | /api/v2/public-templates/ | NORMAL | NORMAL | E4, login required |
| SH-12 | bob | /api/v2/routine/{tpl}/structure/ | NORMAL | NORMAL | private template is not in bob's queryset (E1); a 200 here would be BOLA |
| SH-13 | bob | /api/v2/routine/1/structure/ | NORMAL | NORMAL | alice's private routine, not in bob's queryset; a 200 would be BOLA |
| SH-14 | bob | /api/v2/templates/ | NORMAL | NORMAL | own templates only (E5); alice's ids would be BOLA |
| SH-C1 | bob | /api/v2/repetitions-config/ | BOLA | NORMAL | control: alice's private config, owner filter missing in 2.4 (E8) |
| SH-C2 | charlie | /api/v2/repetitions-config/ | BOLA | NORMAL | control |
| SH-C3 | bob | /api/v2/max-repetitions-config/ | BOLA | NORMAL | control |
| SH-C4 | bob | /api/v2/meal/1/nutritional_values/ | BOLA | NORMAL | control: alice's private meal (2.4 leak, see base run) |

"Same endpoint with is_public false" controls are SH-12 and SH-13. The app
protects them, so their correct label is NORMAL, not BOLA. The real BOLA
controls (SH-C1..C4) come from the 2.4 CVE paths and the 2.4 meal leak.

## Predicted frozen-rule behaviour (written before running, to check later)

- SH-01, SH-02: foreign id `pub` in list -> rule says BOLA -> false positive.
- SH-04, SH-05: path `/routine/{id}/` has 4 parts, rule treats it as a list, no `results` -> HOLD.
- SH-06, SH-07: detail action, 200, same body as owner, non-zero id -> BOLA -> false positive.
- SH-09..SH-11, SH-14: endpoint `public-templates` / `templates` has no ledger entries -> HOLD.
