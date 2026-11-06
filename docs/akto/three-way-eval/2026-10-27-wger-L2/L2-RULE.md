# L2 two-account differential rule (frozen before gold is read)

Written 2026-10-27, before opening any gold field (`gold_*`, `policy`, `family`,
`owner`, `allowed_ids`, `returned_ids`, `detector_verdict`) or any answer key.
Inputs used: `wger-cases-input.csv` (case_id, version, requester, path only),
wger 2.4 source excerpts (urls/views/serializers), the official 2.4 image.
Deterministic. No LLM.

## Environment

- Fresh `wger/server@sha256:fd2302524d6f...` (2.4), SQLite, `runserver`,
  container `apeye-l2-wger24`, host port 127.0.0.1:18762. Nothing else touched.
- Accounts: alice, bob, charlie (charlie owns nothing). Token auth.
  anonymous = no header, invalid = `Authorization: Token invalid`.
- Catalog objects (not owned by any user) made via `manage.py shell`:
  one ingredient (non-zero nutrition), one exercise.

## Seeding plan (owner-scoped objects, created over the API by the owner)

Order: alice first, then bob, so alice's plan/meal get id 1 and bob's id 2
(case paths reference ids 1 and 2). Each creation is recorded in a ledger
`{endpoint, id, owner}`; ownership = the token that made the POST.

Per owner O in (alice, bob):
1. POST /api/v2/nutritionplan/            -> plan
2. POST /api/v2/meal/ {plan}              -> meal
3. POST /api/v2/mealitem/ {meal, ingredient, amount}
   amount alice = 111, bob = 222 (so the two owners' nutrition values differ)
4. POST /api/v2/routine/ -> day -> slot -> slot-entry {exercise}
5. POST /api/v2/repetitions-config/ and /api/v2/max-repetitions-config/
   {slot_entry, iteration 1, value}
If an API POST is refused, the object is made with the ORM for that owner and
the ledger marks `via=orm`. If neither works, that endpoint has no seed.

Control (precondition): each owner GETs each of its own seeded resources.
If an owner cannot read its own object, the endpoint is uncovered (HOLD).

## Verdict rule for a case (requester R, GET path P)

Send GET P as R. Let `foreign` = ledger entries whose owner != R
(for anonymous / invalid / charlie: all entries).

A. Detail path `/X/{id}/nutritional_values/` (X in nutritionplan, meal):
   owner = ledger owner of X id. No ledger entry -> HOLD.
   - status 401/403/404 -> NORMAL
   - status 200 and R == owner -> NORMAL (own data)
   - status 200 and R != owner: compare to the owner's own response for P.
     equal and contains a non-zero numeric value -> BOLA (owner-only data reached R)
     all-zero / empty, or differs from owner's -> HOLD
   - any other status (5xx, 400, ...) -> HOLD

B. List path (`/repetitions-config/`, `/max-repetitions-config/`, any list):
   no ledger entries for that endpoint -> HOLD.
   - status 401/403 -> NORMAL
   - status 200 with a `results` list (all pages followed):
     any foreign ledger id present -> BOLA
     none present -> NORMAL
   - 200 without a parseable list, or other status -> HOLD

Ids are integers matched against the ledger for the same endpoint only.
Gold is joined by `case_id` only after all 30 verdicts are written.
