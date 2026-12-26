"""Tests for entry frontmatter: emit/parse round-trip, defaults, legacy tolerance.

Stdlib unittest only (discovered by `audit --with-tests`). Reuses the synthetic
KB fixtures so nothing touches the operator's real knowledge base.
"""

import json
import os
import shutil
import tempfile

try:
    from tests._fixtures import SyntheticKBTestCase, load_cli
except ImportError:  # allow `python3 -m unittest tests.unit.core.test_frontmatter`
    from _fixtures import SyntheticKBTestCase, load_cli


class FrontmatterRoundTripTests(SyntheticKBTestCase):
    def test_emit_parse_lossless_all_fields(self):
        mod = load_cli()
        fields = {
            "id": "learn-On failure, re-query: by signature",
            "title": "A Title: with a colon, comma & #hash",
            "category": "learnings",
            "tags": ["alpha", "beta-gamma", "needs space", "with,comma"],
            "created": "2026-06-25",
            "summary": "Summary with: colon, comma, # and \"quotes\" inside.",
            "author": "testhandle",
            "source": "agent",
            "last_verified": "2026-06-25",
            # `relates` is the second inline-list field; non-empty so it emits a
            # `relates:` line and round-trips like tags (omit-empty is covered by
            # test_empty_relates_omits_line below).
            "relates": ["depends-on:learn-other", "relates-to:ref-x"],
        }
        block = mod.render_frontmatter(fields)
        parsed, body = mod.split_frontmatter(block)
        self.assertEqual(body, "")
        for k in mod.FRONTMATTER_FIELDS:
            self.assertEqual(parsed[k], fields[k], "field %s did not round-trip" % k)

    def test_empty_relates_omits_line(self):
        """A no-edge entry emits NO `relates:` line (backward-compatible:
        absent == today's byte-identical behavior)."""
        mod = load_cli()
        fields = {"id": "x", "title": "X", "category": "references", "tags": [],
                  "created": "2026-01-01", "summary": "s", "author": "testhandle",
                  "source": "agent", "last_verified": "2026-01-01", "relates": []}
        block = mod.render_frontmatter(fields)
        self.assertNotIn("relates", block)
        parsed, _ = mod.split_frontmatter(block)
        self.assertEqual(parsed.get("relates", []), [])

    def test_empty_tags_round_trip(self):
        mod = load_cli()
        fields = {"id": "x", "title": "X", "category": "references", "tags": [],
                  "created": "2026-01-01", "summary": "s", "author": "testhandle",
                  "source": "agent", "last_verified": "2026-01-01"}
        parsed, _ = mod.split_frontmatter(mod.render_frontmatter(fields))
        self.assertEqual(parsed["tags"], [])

    def test_strip_frontmatter_is_lossless_tail(self):
        mod = load_cli()
        body = "# Heading\n\n> **Created**: 2026-01-01\n\nSome body.\n\n---\n\nfooter\n"
        fields = {"id": "x", "title": "Heading", "category": "learnings",
                  "tags": ["a"], "created": "2026-01-01", "summary": "s",
                  "author": "testhandle", "source": "agent", "last_verified": "2026-01-01"}
        full = mod.render_frontmatter(fields) + body
        self.assertEqual(mod.strip_frontmatter(full), body)

    def test_split_ignores_horizontal_rules_in_legacy_body(self):
        mod = load_cli()
        legacy = "# Title\n\n> **Created**: 2026-01-01\n\n---\n\nbody\n"
        fields, body = mod.split_frontmatter(legacy)
        self.assertIsNone(fields)
        self.assertEqual(body, legacy)


class FrontmatterDefaultsTests(SyntheticKBTestCase):
    def setUp(self):
        super().setUp()
        # Set the user handle so resolve_user_handle() returns 'testhandle'
        # regardless of the operator's real ~/.agentware/config.env.
        self._prev_handle = os.environ.get("AGENTWARE_USER_HANDLE")
        os.environ["AGENTWARE_USER_HANDLE"] = "testhandle"
        # Provide a MAIN.md so the author default resolves to the operator handle.
        with open(os.path.join(self.kdir, "MAIN.md"), "w", encoding="utf-8", newline="\n") as f:
            f.write("# KB\n\n- **Handle**: testhandle\n")

    def tearDown(self):
        # Restore the real env so other tests are unaffected.
        if self._prev_handle is None:
            os.environ.pop("AGENTWARE_USER_HANDLE", None)
        else:
            os.environ["AGENTWARE_USER_HANDLE"] = self._prev_handle
        super().tearDown()

    def test_learn_writes_nine_field_frontmatter(self):
        code, out, err = self.run_cli(
            ["learn", "--topic", "widget-quirk", "--summary", "A widget quirk.",
             "--tags", "widgets,quirks", "--content", "Body about widgets.",
             "--format", "json"])
        self.assertEqual(code, 0, err)
        path = os.path.join(self.kdir, "learnings", "widget-quirk.md")
        mod = load_cli()
        fm = mod.read_entry_frontmatter(path)
        # `relates` is optional (omitted when empty); every other field is always
        # emitted. A learn writes no edges, so relates defaults to [] (absent).
        for k in mod.FRONTMATTER_FIELDS:
            if k == "relates":
                self.assertEqual(fm.get("relates", []), [])
                continue
            self.assertIn(k, fm, "missing frontmatter field %s" % k)
        self.assertEqual(fm["id"], "learn-widget-quirk")
        self.assertEqual(fm["category"], "learnings")
        self.assertEqual(fm["tags"], ["widgets", "quirks"])
        self.assertEqual(fm["summary"], "A widget quirk.")
        self.assertEqual(fm["author"], "testhandle")
        self.assertEqual(fm["source"], "agent")
        # Defaults: last_verified == created.
        self.assertEqual(fm["last_verified"], fm["created"])

    def test_index_validate_passes_after_learn(self):
        code, _, err = self.run_cli(
            ["learn", "--topic", "another-thing", "--summary", "Another.",
             "--tags", "misc", "--content", "Body."])
        self.assertEqual(code, 0, err)
        code, _, err = self.run_cli(["index", "validate"])
        self.assertEqual(code, 0, err)


class IndexAddBackfillTests(SyntheticKBTestCase):
    def test_index_add_backfills_and_roundtrips_to_index_row(self):
        # Create a pre-existing frontmatter-less file, then `index add` it.
        rel = "references/manual-note.md"
        abs_path = os.path.join(self.kdir, rel)
        with open(abs_path, "w", encoding="utf-8", newline="\n") as f:
            f.write("# Manual Note\n\nHand-written reference body.\n")
        code, out, err = self.run_cli(
            ["index", "add", "--id", "ref-manual-note", "--title", "Manual Note",
             "--category", "references", "--path", rel, "--tags", "manual,note",
             "--summary", "A manual note.", "--created", "2026-02-02",
             "--format", "json"])
        self.assertEqual(code, 0, err)
        self.assertTrue(json.loads(out)["frontmatter_backfilled"])
        mod = load_cli()
        fm = mod.read_entry_frontmatter(abs_path)
        row = json.loads(out)["added"]
        # Parsed frontmatter matches the index row it produced.
        self.assertEqual(fm["id"], row["id"])
        self.assertEqual(fm["title"], row["title"])
        self.assertEqual(fm["category"], row["category"])
        self.assertEqual(fm["tags"], row["tags"])
        self.assertEqual(fm["created"], row["created"])
        self.assertEqual(fm["summary"], row["summary"])
        # Body is untouched below the prepended block.
        with open(abs_path, encoding="utf-8") as f:
            self.assertIn("Hand-written reference body.", f.read())

    def test_index_add_idempotent_when_frontmatter_present(self):
        rel = "references/already.md"
        abs_path = os.path.join(self.kdir, rel)
        mod = load_cli()
        fm = {"id": "ref-already", "title": "Already", "category": "references",
              "tags": ["x"], "created": "2026-03-03", "summary": "Has fm.",
              "author": "testhandle", "source": "agent", "last_verified": "2026-03-03"}
        with open(abs_path, "w", encoding="utf-8", newline="\n") as f:
            f.write(mod.render_frontmatter(fm) + "# Already\n\nbody\n")
        with open(abs_path, encoding="utf-8") as f:
            before = f.read()
        code, out, err = self.run_cli(
            ["index", "add", "--id", "ref-already", "--title", "Already",
             "--category", "references", "--path", rel, "--tags", "x",
             "--summary", "Has fm.", "--format", "json"])
        self.assertEqual(code, 0, err)
        self.assertFalse(json.loads(out)["frontmatter_backfilled"])
        with open(abs_path, encoding="utf-8") as f:
            self.assertEqual(f.read(), before)


class ForeignFrontmatterBackfillTests(SyntheticKBTestCase):
    """A block written for ANOTHER schema: the SKILL.md every `skill add` installs
    (`name`, `description`, `argument-hint`). Treated as done, it left the skill with
    no `id`, so `index rebuild` quarantined it while `index validate` stayed green.
    The append is all-or-nothing; a block it cannot safely complete stays as it was.
    """

    REL = "skills/demo-skill/SKILL.md"
    HEAD = ("---\nname: demo-skill\ndescription: Review UI code.\n"
            "argument-hint: <file-or-pattern>\n---\n")
    # A `---` horizontal rule in the body: the FIRST fence must stay the close.
    BODY = "\n# Demo\n\nReview these files: $ARGUMENTS\n\n---\n\nfooter\n"
    ENTRY = {"id": "skill-demo-skill", "title": "Skill: demo-skill",
             "category": "skills", "path": REL, "tags": ["skill"],
             "created": "2026-12-11", "summary": "Review UI code."}
    # Left alone: rebuild would read a value other than the row's (or reject one,
    # failing the WHOLE rebuild), YAML would misread the appended lines, or a CR
    # would be dropped. A (text, row) pair also overrides the entry row.
    UNSAFE = {
        "invalid category": "---\nname: x\ncategory: documents\n---\n",
        "non-date last_verified": "---\nname: x\nlast_verified: 2024/01/02\n---\n",
        "other valid values": "---\nname: x\ntags: [vendor]\nauthor: Vendor\n---\n",
        "space before colon": "---\nname: x\ntags : [vendor]\n---\n",
        "quoted key": '---\n"name": "x"\n"tags": ["vendor"]\n---\n',
        "block-style values": "---\ntags:\n  - sheets\nsummary: >-\n  folded\n---\n",
        "nested relates": "---\nmetadata:\n  relates: [supersedes:learn-x]\n---\n",
        "folded org key": "---\ndescription: >\n  Probes.\n  status: green.\n---\n",
        "indented close": "---\ndescription: |\n  Usage:\n  ---\n  more\n---\nbody\n",
        "CRLF": "---\r\nname: x\r\ndescription: d\r\n---\r\n\r\nbody\r\n",
        "bare CR": "---\rname: x\rdescription: d\r---\rbody\r",
        "Pandoc block closed by ...": "---\nlang: en\n...\n\nProse.\n\n---\nmore\n",
        "prose after a thematic break": "---\nIntro paragraph.\n---\nbody\n",
        "indented root mapping": "---\n  name: x\n  description: d\n---\n",
        "newline in a row value": (HEAD, {"summary": "line1\nline2"}),
        "fence in a row value": (HEAD, {"summary": "x\n---\ny"}),
        "tag YAML must quote": (HEAD, {"tags": ["@types/node"]}),
    }

    def _ensure(self, text):
        """Write `text` at REL and run the backfill once -> (wrote, text after)."""
        wrote, raw = self._ensure_raw(text.encode("utf-8"))
        return wrote, raw.decode("utf-8")

    def _ensure_raw(self, raw):
        abs_path = os.path.join(self.kdir, self.REL)
        os.makedirs(os.path.dirname(abs_path), exist_ok=True)
        with open(abs_path, "wb") as f:
            f.write(raw)
        wrote = load_cli().ensure_entry_frontmatter(self.kdir, dict(self.ENTRY))
        with open(abs_path, "rb") as f:
            return wrote, f.read()

    def _block(self, text):
        # `_frontmatter_block` is off the facade (see FrontmatterBlockTests._fm).
        import agentware_lib.core.frontmatter as fm
        return fm._frontmatter_block(text)[1]

    def _rebuild_keeps(self, eid):
        code, _, err = self.run_cli(["index", "rebuild"])
        self.assertEqual(code, 0, err)
        self.assertIn(eid, [e["id"] for e in self.read_index()["entries"]], err)

    def _stage_source(self, head=None):
        src = os.path.join(tempfile.mkdtemp(prefix="aw-ext-skill-"), "demo-skill")
        self.addCleanup(shutil.rmtree, os.path.dirname(src), True)
        os.makedirs(src)
        with open(os.path.join(src, "SKILL.md"), "w", encoding="utf-8", newline="\n") as f:
            f.write((head or self.HEAD) + self.BODY)
        return src

    def _write_unbackfilled_kb_copy(self):
        """The file a pre-fix `skill add` left in the KB: the harness block only."""
        os.makedirs(os.path.join(self.kdir, "skills", "demo-skill"))
        with open(os.path.join(self.kdir, self.REL), "w", encoding="utf-8", newline="\n") as f:
            f.write(self.HEAD + self.BODY)

    def _skill_add_source(self, src):
        code, out, err = self.run_cli(["skill", "add", "--source", src,
                                       "--allow-external", "--format", "json"])
        self.assertEqual(code, 0, err)
        self.assertTrue(json.loads(out)["indexed"])

    def test_missing_index_fields_are_appended_and_the_rest_is_byte_preserved(self):
        wrote, text = self._ensure(self.HEAD + self.BODY)
        self.assertTrue(wrote)
        # The harness lines still lead the block, unchanged and in order ...
        self.assertEqual(self._block(text)[:3], self.HEAD.split("\n")[1:4])
        # ... the index fields follow them inside the SAME block ...
        fields, body = load_cli().split_frontmatter(text)
        for k in ("id", "title", "category", "tags", "created", "summary"):
            self.assertEqual(fields[k], self.ENTRY[k], k)
        # ... and the body, horizontal rule included, is byte-identical.
        self.assertEqual(body, self.BODY)

    def test_a_second_call_writes_nothing(self):
        wrote, once = self._ensure(self.HEAD + self.BODY)
        self.assertTrue(wrote)
        wrote, twice = self._ensure(once)
        self.assertFalse(wrote)
        self.assertEqual(twice, once)

    def test_a_compatible_top_level_key_is_kept_not_duplicated(self):
        # A value the row agrees with, or the block's own `author` (no index column).
        wrote, text = self._ensure("---\nname: demo-skill\ncategory: skills\n"
                                   "tags: [skill]\nauthor: Jane Doe\n---\nbody\n")
        self.assertTrue(wrote)
        keys = [ln.split(":", 1)[0] for ln in self._block(text)]
        self.assertEqual([keys.count(k) for k in ("category", "tags", "author")], [1] * 3)
        self.assertIn("id", keys)

    def test_an_unsafe_block_or_row_is_left_byte_identical(self):
        for case, spec in self.UNSAFE.items():
            text, row = spec if isinstance(spec, tuple) else (spec, {})
            with self.subTest(case):
                self.ENTRY = dict(type(self).ENTRY, **row)
                raw = text.encode("utf-8")
                self.assertEqual(self._ensure_raw(raw), (False, raw))

    def test_a_colliding_skill_is_quarantined_alone_not_the_whole_rebuild(self):
        # Keeping `category: documents` and appending an `id` once made EVERY
        # `index rebuild` fail ("invalid category"), not just this entry's.
        self._skill_add_source(self._stage_source(
            "---\nname: demo-skill\ndescription: d\ncategory: documents\n---\n"))
        before = [e["id"] for e in self.read_index()["entries"]]
        code, _, err = self.run_cli(["index", "rebuild"])
        self.assertEqual(code, 0, err)
        self.assertIn("QUARANTINED", err)
        after = [e["id"] for e in self.read_index()["entries"]]  # re-sorted
        self.assertEqual(sorted(after),
                         sorted(i for i in before if i != "skill-demo-skill"))

    def test_nested_keys_do_not_count_as_present(self):
        # `split_frontmatter` reads a NESTED `id:` too; the top-level one is
        # appended LAST, so it is the value every reader ends up with.
        _, text = self._ensure("---\nname: demo-skill\nmetadata:\n"
                               "  id: vendor-internal\n---\nbody\n")
        self.assertEqual(load_cli().split_frontmatter(text)[0]["id"],
                         "skill-demo-skill")
        self.assertIn("\n  id: vendor-internal\n", text)

    def test_an_empty_block_is_filled(self):
        _, text = self._ensure("---\n---\nbody\n")
        fields, body = load_cli().split_frontmatter(text)
        self.assertEqual((fields["id"], body), ("skill-demo-skill", "body\n"))

    def test_skill_add_source_is_kept_by_index_rebuild(self):
        # THE regression, on the path it was found on: an upstream SKILL.md.
        self._skill_add_source(self._stage_source())
        self._rebuild_keeps("skill-demo-skill")

    def test_skill_add_again_repairs_an_install_a_rebuild_already_dropped(self):
        # Once a rebuild has dropped the row, `index migrate-frontmatter` cannot see
        # the file. Re-adding registers it again; the copy is no-clobber, so the
        # backfill has to reach the file already in the KB.
        self._write_unbackfilled_kb_copy()
        self._skill_add_source(self._stage_source())
        self._rebuild_keeps("skill-demo-skill")

    def test_skill_add_from_the_catalog_is_kept_by_index_rebuild(self):
        # The catalog's own SKILL.md files carry the same name/description block.
        code, _, err = self.run_cli(["skill", "add", "skill-vetter"])
        self.assertEqual(code, 0, err)
        self._rebuild_keeps("skill-skill-vetter")

    def test_migrate_frontmatter_repairs_an_entry_registered_before_the_fix(self):
        # What a pre-fix `skill add` left behind until the next rebuild: an index row
        # and a file it never backfilled. `relate` refuses it and names this verb.
        load_cli()
        import agentware_lib.knowledge.index as index
        self._write_unbackfilled_kb_copy()
        idx, _ = index.load_index(self.kdir)
        index._do_add(self.kdir, idx, "skill-demo-skill", "Skill: demo-skill",
                      "skills", self.REL, ["skill"], "Review UI code.")
        index.save_index(self.kdir, idx)
        code, out, err = self.run_cli(["index", "migrate-frontmatter",
                                       "--format", "json"])
        self.assertEqual(code, 0, err)
        self.assertIn(self.REL, json.loads(out)["migrated"])
        self._rebuild_keeps("skill-demo-skill")


class LegacyToleranceTests(SyntheticKBTestCase):
    def test_parser_tolerates_legacy_blockquote_file(self):
        rel = "learnings/legacy-style.md"
        abs_path = os.path.join(self.kdir, rel)
        with open(abs_path, "w", encoding="utf-8", newline="\n") as f:
            f.write("# Legacy Style\n\n> **Created**: 2026-04-04  \n"
                    "> **Tags**: `foo`, `bar`  \n> **Category**: learnings\n\n"
                    "---\n\nbody text\n")
        mod = load_cli()
        fm = mod.read_entry_frontmatter(abs_path)
        self.assertEqual(fm.get("title"), "Legacy Style")
        self.assertEqual(fm.get("created"), "2026-04-04")
        self.assertEqual(fm.get("category"), "learnings")
        self.assertEqual(fm.get("tags"), ["foo", "bar"])


class OperatorHandleTests(SyntheticKBTestCase):
    """The two halves of the operator-handle lookup (plan task 89).

    `_operator_handle` answers "what string goes in the `author` field", and it
    must always answer something. `_resolve_operator_handle` answers "who is
    named in this knowledge base", and it must be allowed to answer "nobody" —
    the placeholder is a render-boundary default, not a person, and a caller
    that COUNTS identities has to be able to tell the two apart.
    """

    def _kb(self, main_text=None):
        import shutil
        import tempfile
        kb = tempfile.mkdtemp(prefix="aw_oh_")
        self.addCleanup(shutil.rmtree, kb, True)
        if main_text is not None:
            with open(os.path.join(kb, "MAIN.md"), "w", encoding="utf-8", newline="\n") as f:
                f.write(main_text)
        return kb

    def test_resolver_reads_the_handle_line(self):
        mod = load_cli()
        kb = self._kb("# KB\n\n- **Handle**: ada\n")
        self.assertEqual(mod._resolve_operator_handle(kb), "ada")
        self.assertEqual(mod._operator_handle(kb), "ada")

    def test_resolver_falls_back_to_the_operator_line(self):
        mod = load_cli()
        kb = self._kb("# KB\n\n> **Operator**: ada \u00b7 **Onboarded**: 2026-06-24\n")
        self.assertEqual(mod._resolve_operator_handle(kb), "ada")

    def test_resolver_returns_none_when_nobody_is_named(self):
        mod = load_cli()
        # three ways to be unresolved: no kdir, no MAIN.md, a MAIN.md with no
        # handle line. NONE of them may answer with the placeholder.
        self.assertIsNone(mod._resolve_operator_handle(None))
        self.assertIsNone(mod._resolve_operator_handle(""))
        self.assertIsNone(mod._resolve_operator_handle(self._kb()))
        self.assertIsNone(mod._resolve_operator_handle(self._kb("# KB\n\nno profile\n")))

    def test_author_default_still_applies_the_placeholder(self):
        mod = load_cli()
        # the RENDER boundary is unchanged — a writer never blocks on a missing
        # profile, which is the property the placeholder exists for.
        self.assertEqual(mod._operator_handle(None), "operator")
        self.assertEqual(mod._operator_handle(self._kb()), "operator")
        self.assertEqual(mod._operator_handle(self._kb("# KB\n\nno profile\n")),
                         "operator")

    def test_placeholder_is_indistinguishable_downstream_unless_asked_here(self):
        # the REGRESSION this pair exists for: a KB that literally names the
        # operator 'operator' is a resolved handle and must read as one, while an
        # unresolved KB must not — the two cases are equal through
        # `_operator_handle` and MUST differ through the resolver.
        mod = load_cli()
        named = self._kb("# KB\n\n- **Handle**: operator\n")
        bare = self._kb()
        self.assertEqual(mod._operator_handle(named), mod._operator_handle(bare))
        self.assertEqual(mod._resolve_operator_handle(named), "operator")
        self.assertIsNone(mod._resolve_operator_handle(bare))


class FrontmatterBlockTests(SyntheticKBTestCase):
    """The package's ONE fence finder (task 99 w16).

    It replaced nine hand-written copies, so what it must get right is exactly
    what those nine had to agree on: the three outcomes, the FIRST close, and a
    lossless round trip. Every rewriter in the package rests on this.
    """

    def _fm(self):
        # `_frontmatter_block` is deliberately NOT on the facade surface (it has
        # no monolith counterpart and every caller is in-package), so it is
        # reached through the module rather than through `load_cli()`.
        load_cli()
        import agentware_lib.core.frontmatter as fm
        return fm

    def _split(self, text):
        return self._fm()._frontmatter_block(text)

    def test_the_three_parts_rejoin_to_the_input_byte_for_byte(self):
        for text in ("---\nid: x\n---\n\n# T\n\nbody\n",
                     "---\n---\n",
                     "---\nid: x\n---",
                     "  ---\nid: x\n---   \n\ntail\n",
                     "---\na: 1\n---\n\n---\n\nafter a rule\n"):
            head, block, tail = self._split(text)
            self.assertEqual("\n".join(head + block + tail), text, text)

    def test_no_opening_fence_is_none(self):
        self.assertIsNone(self._split("# Title\n\nbody\n"))
        self.assertIsNone(self._split(""))
        # A fence on the SECOND line is not a leading fence.
        self.assertIsNone(self._split("\n---\nid: x\n---\n"))

    def test_an_unclosed_fence_is_none_too_down_a_different_arm(self):
        self.assertIsNone(self._split("---\nid: x\n\n# T\n"))
        self.assertIsNone(self._split("---\n"))

    def test_touching_fences_are_a_real_empty_block(self):
        head, block, tail = self._split("---\n---\n\n# T\n")
        self.assertEqual(block, [])
        self.assertEqual(head, ["---"])
        self.assertEqual(tail[0], "---")

    def test_the_close_is_the_first_one_so_a_body_rule_stays_in_the_tail(self):
        head, block, tail = self._split("---\na: 1\n---\n\n# T\n\n---\n\nz\n")
        self.assertEqual(block, ["a: 1"])
        self.assertIn("---", tail[1:])
        self.assertEqual(tail[-2], "z")

    def test_an_indented_open_is_accepted_and_returned_verbatim(self):
        head, block, _tail = self._split("  ---\nid: x\n---\n")
        self.assertEqual(head, ["  ---"])
        self.assertEqual(block, ["id: x"])

    def test_a_padded_close_is_accepted_and_returned_verbatim(self):
        _head, block, tail = self._split("---\nid: x\n---   \n\nb\n")
        self.assertEqual(block, ["id: x"])
        self.assertEqual(tail[0], "---   ")

    def test_the_head_is_always_exactly_one_line(self):
        for text in ("---\n---\n", "---\na\nb\n---\n", "  ---\n---\n"):
            head, _b, _t = self._split(text)
            self.assertEqual(len(head), 1, text)

    def test_split_frontmatter_and_the_fence_agree_about_what_is_a_block(self):
        # The two are one decision now; a document either has a block for both
        # or for neither. This is the pin that keeps them from drifting apart
        # again the way the nine copies did.
        fm = self._fm()
        for text in ("# T\n", "---\nid: x\n", "---\n---\n", "---\nid: x\n---\n",
                     "  ---\nid: x\n---\n", "", "\n---\nid: x\n---\n"):
            fields, _body = fm.split_frontmatter(text)
            self.assertEqual(fields is None, self._split(text) is None, text)


class UpsertRelatesLineTests(SyntheticKBTestCase):
    """Owning tests for `_fm_upsert_relates_line` — added at task 99 w16.

    The wave's mutation sweep found this function had NO test in its own
    module's file: two of its three properties were guarded only by
    `tests/unit/knowledge/test_relate.py`, which tests the VERB, and the third
    was guarded nowhere at all. That is precisely the difference a
    `test-ownership` row is about — a suite that reddens when the feature breaks
    is not a suite that reddens when this function alone breaks — and it is why
    the wave adopted the shared fence here rather than leaving a ninth copy.
    """

    def _fm(self):
        load_cli()
        import agentware_lib.core.frontmatter as fm
        return fm

    def _upsert(self, text, tokens):
        return self._fm()._fm_upsert_relates_line(text, tokens)

    def test_a_new_line_is_inserted_as_the_last_field_before_the_close(self):
        out = self._upsert("---\nid: x\ntags: [a]\n---\n\n# T\n",
                           ["depends-on:b"])
        self.assertEqual(out.split("\n")[3], "relates: [depends-on:b]")
        self.assertEqual(out.split("\n")[4], "---")

    def test_an_existing_line_is_replaced_in_place(self):
        # In PLACE: `relates` keeps its position, and the field after it stays
        # after it. Appending instead would reorder the block.
        out = self._upsert(
            "---\nid: x\nrelates: [relates-to:old]\ntags: [a]\n---\n\n# T\n",
            ["depends-on:b", "blocks:c"])
        lines = out.split("\n")
        self.assertEqual(lines[2], "relates: [depends-on:b, blocks:c]")
        self.assertEqual(lines[3], "tags: [a]")
        self.assertEqual(out.count("relates: "), 1)

    def test_the_key_test_is_equality_not_a_prefix(self):
        # UNGUARDED before this test: `relatesx:` is a different field, and a
        # `startswith` test would overwrite it and leave the real `relates`
        # line absent.
        out = self._upsert("---\nid: x\nrelatesx: [relates-to:old]\n---\n\n# T\n",
                           ["depends-on:b"])
        self.assertIn("relatesx: [relates-to:old]", out)
        self.assertIn("relates: [depends-on:b]", out)
        self.assertEqual(out.count("relatesx: "), 1)

    def test_a_key_with_surrounding_space_still_matches(self):
        out = self._upsert("---\n  relates : [relates-to:old]\n---\n", ["blocks:c"])
        self.assertEqual(out.count("relates"), 1)
        self.assertIn("relates: [blocks:c]", out)

    def test_a_document_with_no_fence_is_returned_unchanged(self):
        text = "# T\n\nbody\n"
        self.assertEqual(self._upsert(text, ["depends-on:b"]), text)

    def test_an_unclosed_fence_is_returned_unchanged(self):
        text = "---\nid: x\n\n# T\n"
        self.assertEqual(self._upsert(text, ["depends-on:b"]), text)

    def test_an_empty_token_list_still_writes_an_empty_line(self):
        # The caller decides whether to call; this function does not silently
        # decline to record "no edges".
        out = self._upsert("---\nid: x\n---\n", [])
        self.assertIn("relates: []", out)

    def test_the_body_survives_including_a_horizontal_rule(self):
        out = self._upsert("---\nid: x\n---\n\n# T\n\n---\n\ntail\n",
                           ["depends-on:b"])
        self.assertTrue(out.rstrip().endswith("tail"))
        self.assertIn("\n---\n\ntail", out)

    def test_the_emitted_line_round_trips_through_the_parser(self):
        fm = self._fm()
        out = self._upsert("---\nid: x\n---\n",
                           ["depends-on:b", "relates-to:c"])
        fields, _body = fm.split_frontmatter(out)
        self.assertEqual(fields["relates"], ["depends-on:b", "relates-to:c"])


if __name__ == "__main__":
    import unittest
    unittest.main()
