# expected_changes.json

Location: `<DATA_ROOT>/integration_fixtures/manifest_change_detection_edge_cases/expected_changes.json`,
next to the `V0/` and `V1/` trees. Built on the VM by `python3 scripts/generate.py --fixture`.
Validation oracle only: never read it to make detection decisions.

## Top level

| Key | Type | Meaning |
|---|---|---|
| `schema_version` | int | `1` |
| `fixture` | str | `manifest_change_detection_edge_cases` |
| `from_version`, `to_version` | str | `V0`, `V1` |
| `summary` | object | count per `change` value, plus `unchanged` |
| `changes` | array | one object per changed path (below) |
| `unchanged` | array | `{path, type}` for every path identical in V0 and V1 |

Paths are relative POSIX paths without a leading `./`. The fixture root itself is not listed (it is unchanged).
`type` is `file`, `directory` or `symlink`.

## `changes[]`

| Key | Present for | Meaning |
|---|---|---|
| `path` | all | path in V1 (in V0 for `deleted`) |
| `type` | all | entry type |
| `change` | all | `added`, `deleted`, `modified`, `renamed`, `metadata_only` |
| `source` | `renamed` | V0 path; `path` is the destination |
| `changed_fields` | entries present in both versions | subset of `size_bytes`, `sha256`, `target`, `mode`, `mtime_ns`; empty for `renamed` |
| `before` | all except `added` | V0 attributes (V0 `source` for `renamed`) |
| `after` | all except `deleted` | V1 attributes |

Attributes by type: file `{size_bytes, sha256, mode, mtime_ns}`; directory `{mode, mtime_ns}`;
symlink `{target, mode, mtime_ns}`. `mode` is the integer permission bits (`420` = 0644, `493` = 0755,
`511` = 0777 for symlinks on Linux); `mtime_ns` is an integer nanosecond timestamp.

## Classification rules used

- `added` / `deleted`: path exists only in V1 / only in V0.
- `renamed`: a file deleted at `source` and added at `path` with the same SHA-256, size, mode and mtime,
  and that SHA-256 is unique among regular files in both trees.
- `modified`: content (`sha256`) or symlink `target` differs; other differing fields are listed too.
- `metadata_only`: only `mode` and/or `mtime_ns` differ.
- A directory's mtime changes when an entry inside it is added, deleted or renamed; directories are
  therefore reported as `metadata_only` (`docs`, `links` here).
