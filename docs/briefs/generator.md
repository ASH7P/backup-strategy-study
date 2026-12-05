# Generator session brief

**Your specification is `docs/Phase2_Dataset_Generation_Handoff.docx` together with
`config.yaml`.** They are complete and frozen; follow them exactly, including §2 (scope),
§15 (implementation sequence), §16 (deliverables) and §17 (stop conditions).
This brief only adds environment details and delivery order. If this brief and the
handoff ever disagree, the handoff wins — stop and report the conflict.

## Where things go
- Code: `scripts/generate.py`, `scripts/validate.py`, `scripts/requirements.txt`
  (plus helper modules under `scripts/` if needed). Branch: `gen/<topic>`.
- Output: under DATA_ROOT `/home/azureuser/backup-study` on the VM, using the handoff §11
  layout (`datasets/`, `generation_metadata/`, `validation_reports/`,
  `integration_fixtures/`). Read the root from `config.yaml` (`project.base_dir`);
  never hard-code it elsewhere.
- "The colleague's manifest engine" in the handoff = the engine session (`engine/`).
  Do not write anything there.

## Delivery order (the engine session depends on items 1–2 early)
1. **Integration fixture first** (handoff §12.4): add a CLI entry, e.g.
   `python3 scripts/generate.py --fixture`, that builds
   `integration_fixtures/manifest_change_detection_edge_cases/{V0,V1,expected_changes.json}`
   on the VM. It must be generated, not committed — git cannot store its empty
   directory, permission-only change or timestamp-only change.
   Document the `expected_changes.json` schema in a short `scripts/FIXTURE_SCHEMA.md`
   so the engine session can parse it without guessing.
2. **Small-scale mode**: a reduced-size config (e.g. `--scale small` or a separate test
   config) that exercises every code path — all five datasets' logic, V1–V3, structural
   operations, concentration branches, change logs — in seconds and a few MB. It must not
   write into the real `datasets/` tree (use a separate output root). Validate it with
   `validate.py` before any full run.
3. Full-scale generation, **one dataset at a time**, as heavy jobs (lock + tmux + disk
   check, see root CLAUDE.md). Suggested order: document_heavy → mixed (+ concentration)
   → django → spring_boot → small_files (slowest, most inodes).
4. Reproducibility check (handoff §12.5) and the final implementation report (§15 step 13).

## Notes
- Repository acquisition needs network access from the VM (GitHub). If the pinned commit
  SHA does not match, or a submodule is present, stop (§17).
- Run `--check-config` before anything else and report the result.
- Measure and report real generation times per dataset; downstream planning uses them.
