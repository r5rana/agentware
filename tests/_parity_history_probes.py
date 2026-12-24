"""The parity probes whose subject is the repository's GIT HISTORY.

Split out of `_parity_mutation_rows.py`, which merges this table into
`MUTATION_PROBES`. Every other probe there edits something the package ships;
these edit the gates that read commits and the object store. Same grammar, same
rule: `python3 tests/_parity_sweep.py --row <id>` must print `PASS`.
"""

HISTORY_PROBES = {
    "mod:commit-series-single-identity": {
        "kind": "replace",
        "path": "tests/_commit_series.py",
        "find": "        for role in (\"author\", \"committer\"):\n            if c[\"%s_name\" % role] != name:",
        "replace": "        for role in (\"author\",):\n            if c[\"%s_name\" % role] != name:"
    },
    "mod:commit-series-identity-is-anchored-not-declared": {
        "kind": "replace",
        "path": "tests/_commit_series.py",
        "find": "    for key in (\"name\", \"email\", \"emails\"):",
        "replace": "    for key in ():"
    },
    "mod:contributions-graded-after-the-series": {
        "kind": "replace",
        "path": "tests/_commit_contributions.py",
        "find": "    if PRIVATE_HOST_RE.search(address.rsplit(\"@\", 1)[1]):",
        "replace": "    if False:"
    },
    "mod:object-store-authorship-census": {
        "kind": "replace",
        "path": "tests/_portability_store.py",
        "find": "    out = _git(repo, \"cat-file\", \"--batch-all-objects\",",
        "replace": "    out = _git(repo, \"rev-list\", \"--all\")\n"
                   "    return sorted(_lines(out))\n"
                   "    out = _git(repo, \"cat-file\", \"--batch-all-objects\","
    },
}
