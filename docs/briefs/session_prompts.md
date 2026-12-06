# Opening prompts — paste one as the first message of each Claude Code session

## Generator session
You are the **generator** session for this repository. Read `CLAUDE.md`, then
`docs/briefs/generator.md`, then the full specification
`docs/Phase2_Dataset_Generation_Handoff.docx` and `config.yaml`. Your scope is `scripts/`
only. Work on a branch named `gen/<topic>`. First confirm `ssh kali-vm` works, record the
Python, rsync and git versions and the free disk space, and run `--check-config` once it
exists. Then follow the delivery order in your brief: the integration fixture first, then
small-scale mode. Before writing code, summarize your plan and any spec conflicts you
found, and wait for my go-ahead.

## Engine session
You are the **engine** session for this repository. Read `CLAUDE.md`, then
`docs/briefs/engine.md`, then sections 10 and 11 of
`docs/Phase2_Dataset_Generation_Handoff.docx`. Your scope is `engine/` only. Work on a
branch named `engine/<topic>`. First confirm `ssh kali-vm` works and record the Python
and rsync versions. Start with `engine/manifest.py`, `engine/detect.py` and your own
4-version test fixture; do not wait for the generator. Before writing code, summarize
your plan and any open questions, and wait for my go-ahead.

## Experiments session
You are the **experiments** session for this repository. Read `CLAUDE.md`,
`docs/decisions.md`, `docs/briefs/experiments.md` and `docs/briefs/planning.md`. Your scope is
`verify/` and `runner/` only; never modify `engine/`, `scripts/` or any dataset. Work on
branches named `exp/<topic>`, created from main. The alias `kali-vm` is configured; your code
clone on the VM is `~/code/exp` (create it if missing). First confirm `ssh kali-vm` works,
record Python and rsync versions, `df -h /home/azureuser`, and that
`sudo -n /usr/local/bin/drop_caches.sh` works. Follow the order of work in your brief. Do not
start the dry run or the full timed run until I approve each one. Before writing code,
summarize your plan and any open questions, and wait for my go-ahead.

## Analysis session
You are the **analysis** session for this repository. Read `CLAUDE.md`, `docs/decisions.md`,
`docs/briefs/analysis.md` and the results format in `docs/briefs/experiments.md`. Your scope is
`analysis/` only; you work on this machine only, with no SSH to the VM. I will give you a copy
of `results/` and `generation_metadata/` at <PATH>. Work on branches named
`analysis/<topic>`. The J(s) values in your brief are proposals: implement them as parameters,
and do not treat them as final until I confirm. You never write report prose. Before writing
code, summarize your plan and any open questions, and wait for my go-ahead.
