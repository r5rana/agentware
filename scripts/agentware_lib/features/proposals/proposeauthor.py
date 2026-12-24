"""agentware_lib.features.proposals.proposeauthor -- AUTHORING a skill proposal (layer: features).

Owns: the create-or-increment AUTHORING half of the proposal lifecycle -- the slug
grammar (_SLUG_RE / _valid_proposal_slug), the dedup similarity primitives
(_slug_token_set / near_duplicate_proposal), the proposed-SKILL.md renderer
(_render_proposal_skill_md) and the `skill propose` handler (cmd_skill_propose),
which validates the slug, guards near-duplicates so the frequency signal
accumulates on ONE proposal, creates-or-increments the append-only `.jsonl`
references ledger and rebuilds so the proposal is recall-visible immediately.

Does NOT own: the read-only proposal-ledger + integrity reads (proposal_dir /
proposal_ledger_path / read_proposal_ledger / proposal_count /
existing_proposal_slugs) -> agentware_lib.knowledge.proposals (reached via the
`_kp` module alias); the LISTING/ripeness report (_proposal_refs / _proposal_rows /
RIPE_PROPOSALS_REPORT_REL / write_ripe_proposals_report / cmd_skill_proposals) ->
the sibling agentware_lib.features.proposals.proposalreport; the PROMOTION half
(_promote_frontmatter / cmd_skill_promote) + the `skill` verb registrar
register_skill -> the sibling agentware_lib.features.proposals.proposalpromote;
the skill CATALOG management + static vetter (read_skill_frontmatter /
vet_skill_dir) -> agentware_lib.features.skills (reached via the `_skills`
sibling alias).

Layer deps: features.proposals.proposeauthor -> core (config / dates /
frontmatter / routing) + knowledge (index; knowledge.proposals via `_kp`) + ops
(fleet via `_fleet` for guard_shared_write; freshness `_CONFLICT_JACCARD`
by-name -- a DEFAULT-ARG, so it is a MODULE-level import, not lazy) + retrieval
(corpus via `_corpus` for tokenize) + features SIBLING (skills via `_skills`;
acyclic -- skills does not import proposals). Cross-module FUNCTIONS use module
aliases (never by-name) so the bytecode global-resolve gate does not drag in
their global closures.

Fan-in: 1 (modules that import this; see catalog/modules.json depended_on_by; regen: python3 tests/_manifest_gen.py --write).
"""
import json
import os
import re
import sys

import agentware_lib.core.config as config
import agentware_lib.core.dates as dates
import agentware_lib.core.frontmatter as frontmatter
import agentware_lib.core.routing as routing
import agentware_lib.knowledge.index as index
import agentware_lib.knowledge.proposals as _kp
import agentware_lib.features.skills as _skills
import agentware_lib.retrieval.corpus as _corpus
import agentware_lib.ops.fleet as _fleet
from agentware_lib.ops.freshness import _CONFLICT_JACCARD


_SLUG_RE = re.compile(r"^[a-z0-9][a-z0-9-]*[a-z0-9]$")


def _valid_proposal_slug(slug):
    """A proposal slug is a lowercase kebab identifier (folder-safe, id-safe)."""
    return bool(slug) and bool(_SLUG_RE.match(slug))


# proposal_dir / proposal_ledger_path / read_proposal_ledger / proposal_count /
# existing_proposal_slugs -> agentware_lib.knowledge.proposals (wave-6 seam 7).
# The read-only proposal-staging path resolvers + ledger reader + derived
# worthiness count + staged-slug enumerator. Imported BY NAME above.


def _slug_token_set(slug, body=None):
    """Token set for the dedup similarity check.

    Uses the SAME tokenizer BM25 uses (deterministic), over the slug plus any
    body text, so a near-duplicate procedure filed under a slightly different
    slug is caught and the caller is forced to REUSE the existing slug (so counts
    accumulate on ONE proposal rather than fragmenting).
    """
    return set(_corpus.tokenize("%s %s" % (slug.replace("-", " "), body or "")))


def near_duplicate_proposal(kdir, slug, body=None, threshold=_CONFLICT_JACCARD):
    """Return an existing slug whose token-set Jaccard vs `slug` >= threshold, else None.

    Reuses the shipped `_CONFLICT_JACCARD=0.6` primitive. An EXACT slug match is
    NOT a near-duplicate — that is the create-or-increment path. Read-only.
    """
    target = _slug_token_set(slug, body)
    if not target:
        return None
    best, best_jac = None, 0.0
    for other in _kp.existing_proposal_slugs(kdir):
        if other == slug:
            continue
        ofm = _skills.read_skill_frontmatter(os.path.join(_kp.proposal_dir(kdir, other),
                                                   "SKILL.md"))
        oset = _slug_token_set(other, ofm.get("description"))
        union = target | oset
        if not union:
            continue
        jac = len(target & oset) / len(union)
        if jac >= threshold and jac > best_jac:
            best, best_jac = other, jac
    return best


def _render_proposal_skill_md(slug, kdir, body, author, created):
    """Compose a proposed SKILL.md: full hybrid frontmatter + body.

    Stamps `id: skill-<slug>`, `name`, `category: references` (so the indexer
    never routes it into the skills roster/injection set — Task 5 invariant),
    `description`, `tags`, `author`, `created`, `status: proposed`, and — when the
    kdir resolves an org team — `origin`/`team` so `index rebuild` does not abort
    on missing provenance (F12/F13) and org lint O1 is satisfied. A flat KB emits
    neither org key (byte-identical to a single-team install).
    """
    # First non-empty body line is the routing description; fall back to a stub.
    desc = ""
    for ln in (body or "").splitlines():
        ln = ln.strip().lstrip("#").strip()
        if ln:
            desc = ln
            break
    if not desc:
        desc = "Proposed skill candidate '%s' (awaiting frequency + promotion)." % slug
    lines = ["---",
             "id: skill-%s" % slug,
             "name: %s" % slug,
             "category: references",
             "description: %s" % desc,
             "tags: [skill, proposed]",
             "author: %s" % author,
             "created: %s" % created,
             "status: proposed"]
    origin, team = config._entry_origin_team({}, kdir)
    if origin:
        lines.append("origin: %s" % origin)
    if team:
        lines.append("team: %s" % team)
    lines.append("---")
    lines.append("")
    header = "# %s\n\n" % slug
    return "\n".join(lines) + "\n" + header + (body.rstrip("\n") + "\n" if body.strip() else "")


def _report_dry_run(args, kdir, slug, ref, author, exists, fmt):
    """Print what this proposal WOULD record and return 0 — or None if not a dry run.

    Owns the `--dry-run` TEST as well as the report, so the caller spends one
    branch instead of two: `cmd_skill_propose` sits against a declared ceiling
    row, and the ratchet forbids widening a row to cover a change of mine.
    """
    if not getattr(args, "dry_run", False):
        return None
    would = "increment" if exists else "create"
    if fmt == "json":
        json.dump({"ok": True, "dry_run": True, "slug": slug, "ref": ref,
                   "would": would, "author": author,
                   "proposal_dir": _kp.proposal_dir(kdir, slug)},
                  sys.stdout, ensure_ascii=False, indent=2)
        sys.stdout.write("\n")
    else:
        print("skill propose (dry run): would %s proposal '%s' from ref '%s' "
              "— nothing written." % (would, slug, ref))
    return 0


def _propose_dedup_guard(kdir, slug, body, ref, fmt, exists):
    """Refuse a NEAR-DUPLICATE slug -> 1, or None when there is nothing to refuse.

    Owns the `not exists` TEST as well as the refusal, the way `_report_dry_run`
    owns its own `--dry-run` test: an EXACT slug match is the create-or-increment
    path, not a near-duplicate, so "already staged" is a reason to skip the guard
    rather than a case for the caller to pre-compute. The caller therefore spends
    one branch instead of three, which matters because `_propose_author` sits
    against a declared ceiling row and the ratchet forbids widening a row to
    cover a change of mine.

    The refusal names the EXISTING slug and the exact re-run command, because the
    whole point is to force reuse: a near-identical procedure filed under a new
    slug fragments the frequency signal across two proposals, and neither ever
    reaches the promotion threshold.
    """
    if exists:
        return None
    dup = near_duplicate_proposal(kdir, slug, body)
    if dup is None:
        return None
    sys.stderr.write(
        "agentware: '%s' looks like a near-duplicate of an existing "
        "proposal — did you mean '%s'? Re-run `skill propose --slug %s "
        "--ref %s` to increment it (reuse keeps the frequency signal on "
        "one proposal).\n" % (slug, dup, dup, ref))
    if fmt == "json":
        json.dump({"ok": False, "slug": slug, "reason": "near-duplicate",
                   "did_you_mean": dup}, sys.stdout,
                  ensure_ascii=False, indent=2)
        sys.stdout.write("\n")
    return 1


def _propose_ledger_event(args, ref, author, created):
    """The ledger event dict: the three always-present fields plus two optionals.

    The optionals are OMITTED when unset rather than emitted empty, because the
    ledger is append-only and every reader of it — `proposal_count`, the
    integrity guard, a human reading the audit trail — treats a present key as a
    claim. `sort_keys` at the write site keeps a line byte-stable regardless of
    which optionals a given occurrence carried.
    """
    event = {"ref": ref, "author": author, "date": created}
    run = getattr(args, "run", None)
    if run:
        event["run"] = run
    wl = getattr(args, "worklog_line", None)
    if wl:
        event["worklog_line"] = wl
    return event


def _propose_emit(slug, ref, exists, count, threshold, fmt):
    """The two success renderers, and the ONE place `ripe` is decided.

    `ripe` is DERIVED here (count >= threshold) rather than passed in, so the
    json document's flag and the text renderer's `[RIPE]` suffix cannot disagree
    about the same proposal — they are two spellings of one comparison.
    """
    ripe = count >= threshold
    if fmt == "json":
        json.dump({"ok": True, "slug": slug, "created": not exists,
                   "incremented": exists, "ref": ref,
                   "proposal_count": count, "threshold": threshold,
                   "ripe": ripe,
                   "path": "%s/%s/SKILL.md" % (index.SKILLS_PROPOSED_DIR, slug)},
                  sys.stdout, ensure_ascii=False, indent=2)
        sys.stdout.write("\n")
    else:
        print("%s proposal '%s' (ref=%s) — proposal_count=%d/%d%s"
              % ("CREATED" if not exists else "INCREMENTED", slug, ref,
                 count, threshold, "  [RIPE]" if ripe else ""))
    return 0


def cmd_skill_propose(args):
    """Create-or-increment an agent-PROPOSED skill under `skills-proposed/<slug>`.

    A proposal is a recall-only skill CANDIDATE that graduates to an always-on
    `skills/` skill ONLY on human approval (`skill promote`, Task 7). This command
    is what the POST phase calls for every reusable-procedure candidate:

      - NEW slug  -> create `skills-proposed/<slug>/SKILL.md` (full hybrid
        frontmatter, `status: proposed`) + seed the `.jsonl` ledger at count=1.
      - KNOWN slug -> APPEND a ledger event; `proposal_count` = unique refs, so a
        DISTINCT --ref increments and a REPEAT --ref does NOT inflate.
      - NEAR-DUPLICATE slug (Jaccard >= _CONFLICT_JACCARD vs an existing proposal)
        -> REFUSE with "did you mean <slug>?", forcing reuse so counts accumulate
        on ONE proposal instead of fragmenting across near-identical slugs.

    The ledger is append-only `.jsonl` (git-merge-friendly; the count is derived,
    never stored authoritatively), and `index rebuild` is run so the proposal is
    immediately recall-visible (but never in the skills roster — Task 5).

    TWO LIFECYCLES, ONE NODE (task 54). The two pre-merge trees both shipped
    `skill propose` and meant different things by it: this authoring path, and the
    other tree's on-demand skill-CANDIDATE detection (cluster recurring learnings,
    emit tier-2 PROPOSED drafts, never author or install). The union fixture keeps
    ONE `propose` node, so the two are selected by ARGUMENT rather than by verb:
    authoring requires `--slug`, so its ABSENCE dispatches to detection — which is
    exactly the bare `skill propose` / `skill propose --dry-run` the other tree's
    callers already use. `skill candidates` remains the explicit spelling for the
    same detection path. Without this, a bare `skill propose` failed with
    "--slug must be a lowercase kebab-case identifier (got '')" — a working
    invocation turned into an argument error by a merge.
    """
    slug = (getattr(args, "slug", None) or "").strip()
    ref = (getattr(args, "ref", None) or "").strip()
    fmt = getattr(args, "format", "text")
    if not _valid_proposal_slug(slug):
        sys.stderr.write("agentware: --slug must be a lowercase kebab-case "
                         "identifier (got %r)\n" % slug)
        return 1
    if not ref:
        sys.stderr.write("agentware: --ref must not be empty (the feature/run "
                         "this proposal occurred in)\n")
        return 1
    return _propose_author(args, slug, ref, fmt)


def _propose_author(args, slug, ref, fmt):
    """The PROPOSAL-AUTHORING half of `skill propose` (create-or-increment).

    Split from the selector so the two lifecycles the union fixture folded onto
    one node are two named functions rather than one body with a mode branch —
    the selector stays readable as "which lifecycle", and this stays readable as
    the ledger write it always was. Args are pre-validated by the selector.
    """
    kdir = config.require_knowledge_dir()
    if not kdir:
        return 1
    ok, gerr = _fleet.guard_shared_write(kdir, to_shared=getattr(args, "to_shared", False))
    if not ok:
        sys.stderr.write("agentware: %s\n" % gerr)
        return 1

    body = ""
    if getattr(args, "body", None) is not None:
        body = sys.stdin.read() if args.body == "-" else args.body

    pdir = _kp.proposal_dir(kdir, slug)
    skill_md = os.path.join(pdir, "SKILL.md")
    exists = os.path.isfile(skill_md)

    # Dedup guard ONLY on a genuinely NEW slug (an exact match is increment, not
    # a near-duplicate). Forces reuse so a near-identical procedure accumulates on
    # the existing proposal instead of fragmenting the frequency signal.
    refused = _propose_dedup_guard(kdir, slug, body, ref, fmt, exists)
    if refused is not None:
        return refused

    author = routing.resolve_user_handle() or frontmatter._operator_handle(kdir)
    created = dates._today()

    # --dry-run: report the EFFECT and write nothing. Reached AFTER the validity
    # and near-duplicate checks so a dry run exercises the same refusals a real
    # one would — a dry run that skipped the guards would report success for a
    # proposal the real command rejects, which is worse than no preview at all.
    # `_report_dry_run` returns None when this is NOT a dry run, so the preview
    # costs the caller one branch rather than two (this function sits against a
    # declared ceiling row, and the ratchet forbids widening it to cover a
    # change of mine).
    preview = _report_dry_run(args, kdir, slug, ref, author, exists, fmt)
    if preview is not None:
        return preview

    if not exists:
        os.makedirs(pdir, exist_ok=True)
        with open(skill_md, "w", encoding="utf-8", newline="\n") as f:
            f.write(_render_proposal_skill_md(slug, kdir, body, author, created))

    # Append the ledger event (append-only; one line per occurrence). The count
    # is DERIVED from unique refs — the stored events are the audit trail.
    event = _propose_ledger_event(args, ref, author, created)
    with open(_kp.proposal_ledger_path(kdir, slug), "a", encoding="utf-8", newline="\n") as f:
        f.write(json.dumps(event, ensure_ascii=False, sort_keys=True) + "\n")

    # Recall-visible immediately (never in the skills roster — Task 5 invariant).
    _data, _rosters, rerrs = index.rebuild_kb(kdir)
    if rerrs:
        for e in rerrs:
            sys.stderr.write("agentware: rebuild: %s\n" % e)
        return 1

    return _propose_emit(slug, ref, exists,
                         _kp.proposal_count(kdir, slug),
                         config.resolve_skill_propose_threshold(), fmt)



# resolve_skill_propose_threshold + _parse_skill_propose_threshold now live in
# agentware_lib.core.config (they read only config-owned constants).


_EXPORTS = [
    "_SLUG_RE",
    "_valid_proposal_slug",
    "_slug_token_set",
    "near_duplicate_proposal",
    "_render_proposal_skill_md",
    "cmd_skill_propose",
]
