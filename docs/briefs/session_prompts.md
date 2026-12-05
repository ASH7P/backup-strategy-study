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
