# L2 addendum for wger 2.5 (frozen before 2.5 gold is read)

Base rule `L2-RULE.md` (sha256 19998a53b496e576c24ad46e3518338864f81acdaf4aefac0f26052ca1d5014e) is unchanged.
The verdict rule, seeding plan, seeding order, amounts and controls are the same.

Only these environment values differ:

- Image: `wger/server@sha256:1cac2c62b8d85b54dab16291df802a1cdbf66828201b8df6104db0400320f0df` (2.5).
- Container `apeye-l2-wger25`, host port 127.0.0.1:18763. `apeye-l2-wger24` is stopped first.
- Case filter: `version == '2.5'` in `wger-cases-input.csv` (same 4 columns, no gold).
- Script `l2_run.py` takes version, port and output file from env vars
  (`L2_VERSION`, `L2_PORT`, `L2_OUT`); defaults keep the 2.4 run.

Observed before freezing: the 30 2.5 cases use the same 4 paths and the same
5 requesters as 2.4. No case path points at a shared object type
(public routine, template, trainer view); every seeded object is private.

If 2.5 rejects a seeding POST, the base rule's ORM fallback applies (`via=orm`).
Any other change gets a new addendum, hashed before gold.
