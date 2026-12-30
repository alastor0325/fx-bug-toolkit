"""Structural / contract tests for the whole plugin.

The skills themselves are prompt text (not unit-testable), but their structure
is: valid manifests, valid frontmatter, folder name == `name`, and the
invocable-vs-internal contract. Catches the kind of drift that breaks loading.

    python3 -m unittest discover -s tests
"""
import json
import re
import unittest
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
SKILLS = ROOT / "skills"

# skills deliberately marked `user-invocable: false` (helpers Claude calls, not
# user slash-commands). Keep this in sync with the design.
EXPECTED_INTERNAL = {"spec-check", "download-guard", "source-links", "update-investigation",
                     "triage-apply-feedback"}


def parse_frontmatter(path: Path) -> dict:
    text = path.read_text(encoding="utf-8")
    assert text.startswith("---\n"), f"{path} has no frontmatter"
    end = text.find("\n---", 4)
    assert end != -1, f"{path} frontmatter not closed"
    data = yaml.safe_load(text[4:end])
    assert isinstance(data, dict), f"{path} frontmatter is not a mapping"
    return data



def aspect_section(text, heading):
    """Returns the text from an `###` heading up to the next `###` heading."""
    start = text.index(heading)
    end = text.find("\n### ", start + len(heading))
    return text[start:end if end != -1 else len(text)]

class TestManifests(unittest.TestCase):
    def test_plugin_json_valid(self):
        d = json.loads((ROOT / ".claude-plugin" / "plugin.json").read_text())
        self.assertEqual(d["name"], "fx-bug-toolkit")
        self.assertIn("description", d)

    def test_marketplace_json_valid(self):
        d = json.loads((ROOT / ".claude-plugin" / "marketplace.json").read_text())
        names = [p["name"] for p in d["plugins"]]
        self.assertIn("fx-bug-toolkit", names)


class TestSkills(unittest.TestCase):
    def setUp(self):
        self.skills = sorted(p for p in SKILLS.iterdir() if (p / "SKILL.md").is_file())

    def test_every_skill_has_valid_frontmatter(self):
        for s in self.skills:
            fm = parse_frontmatter(s / "SKILL.md")
            self.assertTrue(fm.get("name"), f"{s.name}: missing name")
            self.assertTrue(fm.get("description"), f"{s.name}: missing description")

    def test_folder_name_matches_frontmatter_name(self):
        # Claude Code uses the folder name as the skill id; keep them in sync.
        for s in self.skills:
            fm = parse_frontmatter(s / "SKILL.md")
            self.assertEqual(fm["name"], s.name, f"{s.name}: name != folder")

    def test_invocable_vs_internal_contract(self):
        internal = set()
        for s in self.skills:
            fm = parse_frontmatter(s / "SKILL.md")
            if fm.get("user-invocable") is False:
                internal.add(s.name)
        self.assertEqual(internal, EXPECTED_INTERNAL)

    def test_every_agent_has_frontmatter_name_matching_filename(self):
        # Claude Code resolves an agent by its frontmatter name; keep it in sync
        # with the filename so `subagent_type` lookups (e.g. firefox-review) work.
        agents = sorted((ROOT / "agents").glob("*.md"))
        self.assertTrue(agents, "no agents found")
        for agent in agents:
            fm = parse_frontmatter(agent)
            self.assertEqual(fm.get("name"), agent.stem,
                             f"{agent.name}: frontmatter name != filename")

    def test_inline_pins_match_versions_manifest(self):
        # `.claude-plugin/versions.json` is the source of truth for pinned deps;
        # the inline pins in skills/ must match it (skill Bash can't read the
        # manifest at runtime). This guards against the "bumped one block,
        # forgot the others" drift the dev loop warns about.
        manifest = json.loads(
            (ROOT / ".claude-plugin" / "versions.json").read_text(encoding="utf-8")
        )
        dash = manifest["firefox-triage-dashboard"]
        bz = manifest["bugzilla-cli"]

        # Triage dashboard: every `REQUIRED="x.y.z"` pin must equal the manifest.
        required_pins = []
        for rel in ("skills/open-triage/SKILL.md", "skills/update/SKILL.md"):
            text = (SKILLS.parent / rel).read_text(encoding="utf-8")
            found = re.findall(r'REQUIRED="([0-9][^"]*)"', text)
            self.assertTrue(found, f"{rel}: no REQUIRED= dashboard pin found")
            required_pins += found
        for v in required_pins:
            self.assertEqual(v, dash, f"dashboard pin {v!r} != versions.json {dash!r}")

        # bugzilla-cli: every `cargo install bugzilla-cli --version X.Y.Z` pin (in
        # /triage's install hint and /update's refresh step) must equal the manifest.
        # (It installs from crates.io now, not `--git …--tag`.)
        bz_tags = []
        for rel in ("skills/triage/SKILL.md", "skills/update/SKILL.md"):
            text = (SKILLS.parent / rel).read_text(encoding="utf-8")
            bz_tags += re.findall(r"bugzilla-cli --version ([0-9]+\.[0-9]+\.[0-9]+)", text)
        self.assertTrue(bz_tags, "no `bugzilla-cli --version …` pin found in the skills")
        for v in bz_tags:
            self.assertEqual(v, bz, f"bugzilla-cli pin v{v} != versions.json v{bz}")

    def test_open_triage_uses_stable_default_port(self):
        # The triage dashboard binds a stable default port so it can be
        # bookmarked (mirrors the viewer's 9000). Guard against a
        # silent regression to the old auto-pick, and never pick a port browsers
        # block as unsafe — e.g. 6000/x11, WHATWG Fetch §port-blocking.
        text = (SKILLS / "open-triage" / "SKILL.md").read_text(encoding="utf-8")
        self.assertIn('DEFAULT_PORT="${PORT:-9001}"', text,
                      "open-triage must declare the stable default port 9001")
        # browser-blocked ports from the Fetch bad-port list that we must not use.
        for bad in ("6000", "6566", "6665", "6666", "6667", "6668", "6669", "6697"):
            self.assertNotIn(f":-{bad}}}", text,
                             f"{bad} is a browser-blocked port (Fetch §port-blocking)")

    def test_open_review_joins_the_running_revue(self):
        # Revue >= 0.3.1 owns the port: one daemon serves every repo, and
        # `revue --repo X` joins it; 0.3.2 selects the worktree at X. The
        # skill must not probe or pick ports.
        text = (SKILLS / "open-review" / "SKILL.md").read_text(encoding="utf-8")
        floor = re.search(r'REQUIRED_REVUE="([0-9.]+)"', text).group(1)
        self.assertGreaterEqual(tuple(map(int, floor.split("."))), (0, 3, 2))
        for v in re.findall(r"Revue ≥ ([0-9]+\.[0-9]+\.[0-9]+)|\(≥ ([0-9.]+)\)", text):
            self.assertEqual(v[0] or v[1], floor, "every stated Revue floor must match REQUIRED_REVUE")
        self.assertIn('revue --repo "$REPO" ${WORKTREE:+"$WORKTREE"} ${PORT:+--port "$PORT"}', text)
        for removed in ("open-review.port", "socket.socket", "SSH_CONNECTION"):
            self.assertNotIn(removed, text, f"open-review must not manage ports itself: {removed!r}")

    def test_open_review_passes_the_worktree_path_to_revue(self):
        # Revue >= 0.3.2 selects the worktree at the --repo path, so the skill
        # passes that path through and keeps no copy of Revue's naming rule.
        text = (SKILLS / "open-review" / "SKILL.md").read_text(encoding="utf-8")
        resolve = text[text.index("## Step 1"):text.index("## Step 2")]
        cases = ["argument is a path", "names the work", "worktree name that Revue shows",
                 "No argument, and the session works in a git worktree", "**Otherwise**"]
        positions = [resolve.find(c) for c in cases]
        self.assertNotIn(-1, positions, "every target case must be listed")
        self.assertEqual(positions, sorted(positions), "target cases must stay in this order")
        for rule in ("worktree list", "git-common-dir", "<<'EOF'"):
            self.assertNotIn(rule, text, f"open-review must leave worktree naming to Revue: {rule!r}")

    def test_profiler_cli_installs_from_npm(self):
        # profiler-cli moved from a git clone + `npm link` that needed a
        # Playwright Firefox to the published @firefox-devtools/profiler-cli
        # package, which has neither requirement.
        for name in ("init", "update"):
            text = (SKILLS / name / "SKILL.md").read_text(encoding="utf-8")
            self.assertIn("npm install -g @firefox-devtools/profiler-cli@latest", text,
                          f"{name} must install profiler-cli from npm")
        for s in self.skills:
            text = (s / "SKILL.md").read_text(encoding="utf-8")
            for stale in ("dpalmeiro/profiler-cli", "playwright install firefox"):
                self.assertNotIn(stale, text, f"{s.name}: stale profiler-cli install step")

    def test_profiler_cli_sessions_are_named_and_stopped(self):
        # A profiler-cli session is a daemon that holds the whole profile in
        # memory and never exits on its own, so a skill that loads one must name
        # it and stop it.
        # Team profiles carry skill text too, so they are checked as well.
        files = [s / "SKILL.md" for s in self.skills] + sorted((SKILLS / "triage" / "teams").glob("*.md"))
        for f in files:
            name = f.relative_to(SKILLS).as_posix()
            text = f.read_text(encoding="utf-8")
            if "profiler-cli load" not in text:
                continue
            self.assertIsNone(re.search(r"profiler-cli load <url>(?! --session)", text),
                              f"{name}: profiler-cli load without --session")
            self.assertIsNotNone(re.search(r"profiler-cli stop\s+--session <id>", text),
                                 f"{name}: loads a profiler-cli session but never stops it")

    def test_triage_comments_follow_ste100(self):
        # Every comment /triage drafts for Bugzilla follows ASD-STE100, and the
        # refine skill re-drafts under the same standard.
        # The A/V rules live in the A/V team profile.
        for name, path in (("triage/teams/av.md", SKILLS / "triage" / "teams" / "av.md"),
                           ("triage-apply-feedback", SKILLS / "triage-apply-feedback" / "SKILL.md")):
            text = path.read_text(encoding="utf-8")
            self.assertIn("ASD-STE100", text, f"{name}: no ASD-STE100 writing standard")
            self.assertIn("20 words max", text, f"{name}: no instruction length limit")
            self.assertIn("Could you please", text, f"{name}: no polite-request rule for named people")

    def test_triage_team_profiles(self):
        # Every team profile is listed in the triage skill and in components.md,
        # has a Profile settings section, and names its components.
        triage = SKILLS / "triage"
        skill = (triage / "SKILL.md").read_text(encoding="utf-8")
        components = (triage / "components.md").read_text(encoding="utf-8")
        profiles = sorted((triage / "teams").glob("*.md"))
        self.assertIn("av", [p.stem for p in profiles], "triage: default av profile missing")
        for p in profiles:
            text = p.read_text(encoding="utf-8")
            self.assertIn(f"teams/{p.stem}.md", skill, f"triage: {p.stem} profile not listed in SKILL.md")
            self.assertIn(f"teams/{p.stem}.md", components, f"triage: {p.stem} profile not in components.md")
            self.assertIn("## Profile settings", text, f"{p.stem}: no Profile settings section")
            self.assertIn("**Components**", text, f"{p.stem}: no component list")
            self.assertIn("**Queue:**", text, f"{p.stem}: no queue")
        self.assertIn('echo "TRIAGE_TEAM=${TRIAGE_TEAM:-av}"', skill, "triage: team resolution missing")

    def test_dom_core_profile_rules(self):
        # DOM Core triage: severity and one comment only, never priority, and an
        # AI-triage note on every comment.
        text = (SKILLS / "triage" / "teams" / "dom-core.md").read_text(encoding="utf-8")
        self.assertIn("never priority", text)
        self.assertIn("No investigation", text)
        self.assertIn("(AI-assisted triage, with review.)", text)
        self.assertIn("Core::<component>", text, "dom-core: components must be product-qualified")

    def test_bug_start_security_approval_section(self):
        # A security bug's investigation carries the sec-approval answers, and
        # its affected-versions part names every supported channel by number.
        text = (SKILLS / "bug-start" / "SKILL.md").read_text(encoding="utf-8")
        start = text.index("**Required Document Structure")
        end = text.index("### After Creating Investigation File")
        template = text[start:end]
        self.assertIn("## Security Approval", template, "bug-start: Security Approval not in the deep template")
        self.assertIn("### Affected versions", template, "bug-start: no Affected versions part in the template")
        for row in ("| Nightly |", "| Beta |", "| Release |", "| ESR {NNN} |", "| ESR {MMM} |"):
            self.assertIn(row, template, f"bug-start: affected-versions table lacks {row}")
        self.assertIn("unverified", template, "bug-start: no fallback verdict for an unchecked branch")
        self.assertIn("status-firefox-esrNNN", template, "bug-start: ESR status-flag form missing")
        self.assertIn("which bug introduced the flaw", template, "bug-start: sec-approval questions missing")
        self.assertIsNone(re.search(r"<https?://", template),
                          "bug-start: <url> links break the skill's own link checker")
        self.assertIn("is the `## Security Approval` section present", text,
                      "bug-start: self-check item for Security Approval missing")
        self.assertIn("- ❌ `## Security Approval`", text,
                      "bug-start: triage mode must omit the Security Approval section")
        update = (SKILLS / "update-investigation" / "SKILL.md").read_text(encoding="utf-8")
        self.assertIn("Security Approval", update, "update-investigation: no mapping for Security Approval")


# The skills the gecko-triage Hackbot agent runs in its cloud container.
HACKBOT_SKILLS = ("analyze-profile", "bug-start", "check-log", "spec-check")
# Tools the container does not have. A Hackbot-mode line may name one only to
# skip or replace it, never as something to run.
HACKBOT_FORBIDDEN = (
    r"bmo-to-md", r"BMO_API_KEY", r"searchfox-cli", r"bugzilla-cli", r"mcp__moz__",
    r"gecko-navigator", r"\bjj\b", r"\bmach\b", r"\bnpm\b", r"(?<![\w-])/update\b",
    r"firefox-wiki", r"\.fx-bug-toolkit", r"/rename\b", r"\bviewer\b", r"TaskCreate",
    r"AskUserQuestion", r"/download-guard", r"/analyze-profile",
)
# The MCP tools the container provides.
HACKBOT_MCP_TOOLS = {
    "mcp__bugzilla__search_bugs", "mcp__bugzilla__get_bugs",
    "mcp__bugzilla__get_bug_comments", "mcp__bugzilla__get_bug_attachments",
    "mcp__searchfox__search_identifier", "mcp__searchfox__search_text",
    "mcp__searchfox__find_definition", "mcp__searchfox__get_function_at_line",
    "mcp__searchfox__get_blame", "mcp__searchfox__get_file",
    "mcp__mozilla_vcs__file_history", "mcp__mozilla_vcs__get_commit_info",
    "mcp__mozilla_vcs__get_commit_diff", "mcp__attachments__fetch_attachment",
}


def hackbot_section(text: str):
    """The line number and body of the `## Hackbot mode` section, up to the next heading or rule."""
    start = text.index("\n## Hackbot mode\n")
    ends = [i for i in (text.find("\n## ", start + 1), text.find("\n---\n", start)) if i != -1]
    return text.count("\n", 0, start) + 1, text[start:min(ends, default=len(text))]


def hackbot_violations(section: str) -> list:
    """Lines that name a forbidden tool other than to skip or replace it."""
    bad = []
    for line in section.splitlines():
        if re.match(r"- (Skip|Never)\b", line):
            continue
        if line.startswith("- Instead of ") and ":" in line:
            line = line.split(":", 1)[1]
        if any(re.search(p, line) for p in HACKBOT_FORBIDDEN):
            bad.append(line.strip())
    return bad


class TestHackbotMode(unittest.TestCase):
    def section(self, name):
        return hackbot_section((SKILLS / name / "SKILL.md").read_text(encoding="utf-8"))[1]

    def test_every_hackbot_skill_has_the_section_near_its_top(self):
        for name in HACKBOT_SKILLS:
            text = (SKILLS / name / "SKILL.md").read_text(encoding="utf-8")
            self.assertEqual(text.count("\n## Hackbot mode\n"), 1, f"{name}: needs one Hackbot mode section")
            line, section = hackbot_section(text)
            self.assertLess(line, 30, f"{name}: Hackbot mode section is not near the top")
            self.assertIn("printenv FX_BUG_TOOLKIT_MODE", section, f"{name}: no env-var check")
            self.assertIn("`hackbot`", section, f"{name}: no mode value")
            self.assertIn("skill runs as written", section,
                          f"{name}: does not say local behavior is unchanged")
            self.assertIn("Never ask a question", section, f"{name}: may ask in an unattended run")
            self.assertNotIn("```", section, f"{name}: Hackbot mode must not carry a command block")

    def test_hackbot_section_runs_no_forbidden_tool(self):
        for name in HACKBOT_SKILLS:
            self.assertEqual(hackbot_violations(self.section(name)), [],
                             f"{name}: Hackbot mode tells the agent to run a local-only tool")

    def test_hackbot_section_names_only_provided_mcp_tools(self):
        for name in HACKBOT_SKILLS:
            for tool in re.findall(r"mcp__\w+", self.section(name)):
                if not tool.startswith("mcp__moz__"):
                    self.assertIn(tool, HACKBOT_MCP_TOOLS, f"{name}: {tool} is not in the container")

    def test_hackbot_violations_catches_a_forbidden_tool(self):
        self.assertEqual(hackbot_violations("- Instead of `jj log`: run `searchfox-cli`."),
                         ["run `searchfox-cli`."])
        self.assertEqual(hackbot_violations("- Run `bmo-to-md 1`."), ["- Run `bmo-to-md 1`."])
        self.assertEqual(hackbot_violations("- Skip `./mach wpt-update`."), [])
        self.assertEqual(hackbot_violations("- Never use AskUserQuestion."), [])
        self.assertEqual(hackbot_violations("- Instead of `jj log`: use file history."), [])

    def test_hackbot_section_covers_each_skills_gaps(self):
        expected = {
            "bug-start": ("mcp__bugzilla__get_bugs", "mcp__bugzilla__get_bug_comments",
                          "**Public: Yes**", "mcp__mozilla_vcs__file_history",
                          "Searchfox revision that the task gives", "$FX_BUG_INVESTIGATION_DIR",
                          "Accept any component", "link check", "lock file", "history log"),
            "check-log": (".moz_log", "mcp__attachments__fetch_attachment", "log-analysis.log"),
            "spec-check": ("mcp__searchfox__search_text", "wpt-update", "report it in your answer",
                           "Security Rules still apply"),
            "analyze-profile": ("tooling gap", "Never install or update", "wiki"),
        }
        for name, needles in expected.items():
            section = self.section(name)
            for needle in needles:
                self.assertIn(needle, section, f"{name}: Hackbot mode lacks {needle!r}")

    def test_provisional_value_rule(self):
        # bug 1955763: a value only grown while later input lands inside it.
        aspect = (ROOT / "agents" / "firefox-review-aspect.md").read_text(encoding="utf-8")
        rule = aspect_section(aspect, "### Values that later input can change")
        for needle in (
            "that value is\nprovisional",
            "concrete input order",
            "is a **BLOCKER** correctness finding",
        ):
            self.assertIn(needle, rule, f"review-aspect provisional rule lacks {needle!r}")
        self.assertIn("If every test uses large in-order chunks, that is a missing-test", aspect,
                      "review-aspect: tests lens lacks the smallest-unit input rule")
        self.assertGreaterEqual(aspect.count("**Values that later input can change**"), 4,
                                "review-aspect: lenses or verifier do not reference the provisional rule")

    def test_spec_first_fix_rules(self):
        # A guard for a state the spec or design can never produce is a review
        # blocker whose fix goes to the cause; investigations treat crash and
        # security bugs on spec algorithm paths as spec work.
        aspect = (ROOT / "agents" / "firefox-review-aspect.md").read_text(encoding="utf-8")
        rule = aspect_section(aspect, "### Guards for forbidden states")
        for needle, why in (
            ("ask whether the spec or the design can ever produce that", "no spec/design question"),
            ("a use-site guard alone is not a valid `fix`", "use-site guard still a valid fix"),
            ("is a **BLOCKER**", "forbidden-state guard is not a blocker"),
            ("Defense in depth is allowed", "no defense-in-depth exemption"),
        ):
            self.assertIn(needle, rule, f"review-aspect canonical rule: {why}")
        self.assertGreaterEqual(aspect.count("**Guards for forbidden states**"), 3,
                                "review-aspect: lenses/verifier do not reference the canonical rule")
        self.assertIn('never\n  return `"ran": false` for such a patch', aspect,
                      "review-aspect: spec lens can still opt out on algorithm paths")
        self.assertIn("is a BLOCKER spec finding at the departure point", aspect,
                      "review-aspect: sync-vs-queued departure is not a blocker")
        self.assertIn("Compare Blink", aspect, "review-aspect: no Blink/WebKit comparison")
        self.assertIn('"corrected_fix"', aspect, "review-aspect: verify output cannot carry a corrected fix")
        review = (SKILLS / "review" / "SKILL.md").read_text(encoding="utf-8")
        self.assertIsNone(re.search(r"N/A\W+no web-visible behaviou?r change", review),
                          "review: the blanket spec N/A carve-out came back")
        self.assertIn("corrected_fix", review, "review: Step 5b ignores a redirected fix")
        self.assertIn("Never fall back to the use-site guard", review,
                      "review: cause fixes outside the commit fall back to guards")
        bug_start = (SKILLS / "bug-start" / "SKILL.md").read_text(encoding="utf-8")
        self.assertIn("can the spec ever produce the", bug_start,
                      "bug-start: no spec-reachability invariant question")
        self.assertIsNone(re.search(r"### Specification Compliance \(if applicable\)", bug_start),
                          "bug-start: spec compliance is optional again")
        self.assertIn("it is not\ninternal: run `/spec-check`", bug_start,
                      "bug-start: crash/sec bugs on algorithm paths still skip spec-check")


class TestSearchfoxPinning(unittest.TestCase):
    """Searchfox links must pin to an indexed revision and a verified line."""

    def setUp(self):
        self.source_links = (SKILLS / "source-links" / "SKILL.md").read_text(encoding="utf-8")

    def test_revision_comes_from_searchfox_cli_permalink(self):
        self.assertIn("searchfox-cli -q", self.source_links)
        self.assertIn("--permalink", self.source_links)

    def test_cited_line_is_verified_at_the_pinned_revision(self):
        self.assertIn("git show <indexed-rev>:<path>", self.source_links)

    def test_local_head_is_not_used_as_the_pin(self):
        self.assertNotIn("1. Get the local revision: `git rev-parse HEAD`", self.source_links)
        self.assertNotIn("If `200`: use this hash", self.source_links)

    def test_review_base_revision_is_the_indexed_revision(self):
        review = (SKILLS / "review" / "SKILL.md").read_text(encoding="utf-8")
        self.assertNotIn("Revision, or `git merge-base main HEAD`)", review)
        self.assertIn("--permalink", review)

    def test_review_runs_in_its_own_context(self):
        # Every orchestrator step sends its whole context again, so /review must
        # not run inside the caller's long conversation. A fork cannot see that
        # conversation or ask a question: the caller names the worktree, and the
        # skill must not review whatever the current directory happens to hold.
        path = SKILLS / "review" / "SKILL.md"
        fm = parse_frontmatter(path)
        self.assertEqual(fm.get("context"), "fork")
        self.assertIs(fm.get("background"), False, "callers read the result in the same turn")
        self.assertIn("worktree path", fm["description"])
        review = path.read_text(encoding="utf-8")
        self.assertIn("$ARGUMENTS", review)
        # `main..HEAD` lists upstream commits on a stacked branch or a shallow clone.
        self.assertNotIn("main..HEAD", review)
        self.assertIn("@{upstream}", review)
        # The reviewers start in the caller's directory, not in the worktree.
        context_md = review[review.index("Write `$CTX_DIR/context.md`"):review.index("## Step 3")]
        self.assertIn("**worktree**", context_md)
        aspect = (ROOT / "agents" / "firefox-review-aspect.md").read_text(encoding="utf-8")
        self.assertIn("the **worktree** that\nit names", aspect)
        present = review[review.index("## Step 7"):review.index("## Priority Definitions")]
        last_item = re.split(r"^\d\. ", present, flags=re.M)[-1]
        self.assertIn("path of the review document", last_item, "callers read the final line")

    def test_review_agent_verifies_lines_at_base_revision(self):
        agent = (ROOT / "agents" / "firefox-review-aspect.md").read_text(encoding="utf-8")
        self.assertIn("git show <base_revision>:<path>", agent)


class TestDiagnosticSkillFacts(unittest.TestCase):
    # Facts the diagnostic skills got wrong before; each was checked against
    # Gecko or the Windows SDK headers.
    def read(self, rel):
        return (SKILLS / rel).read_text(encoding="utf-8")

    def test_check_log_accepts_moz_log_files(self):
        # MOZ_LOG_FILE output always ends in .moz_log, and rotation adds .<N>.
        text = self.read("check-log/SKILL.md")
        validate = text[text.index("## 0. Validate"):text.index("## 1. Read")]
        self.assertIn("`.moz_log`", validate)
        self.assertIn("rotated", validate)

    def test_check_log_reads_history_before_writing_it(self):
        text = self.read("check-log/SKILL.md")
        self.assertLess(text.index("**Before step 1**"), text.index("**After completing the report**"))
        self.assertNotIn('echo "$(date', text, "history values must not go through echo")
        self.assertIn("printf '%s | %s | %s | %s", text)

    def test_hresult_values_match_their_names(self):
        table = self.read("check-log/knowledge/hresult-table.md")
        for code, name in (("0xC00D3E85", "MF_E_SHUTDOWN"), ("0xC00D36B1", "MF_E_BUFFERTOOSMALL"),
                           ("0xC00D36B3", "MF_E_INVALIDSTREAMNUMBER"), ("0xC00D36BA", "MF_E_UNSUPPORTED_SERVICE"),
                           ("0x8004CD12", "DRM_E_TEE_INVALID_HWDRM_STATE")):
            self.assertIn(f"| `{code}` | `{name}`", table)
        for rel in ("check-log/knowledge/hresult-table.md", "check-log/knowledge/mf-media-engine.md"):
            self.assertNotIn("DRM_E_LICENSENOTFOUND", self.read(rel), rel)

    def test_media_signatures_use_strings_gecko_logs(self):
        text = self.read("analyze-profile/SKILL.md")
        self.assertNotIn("Fell back to system clock", text)
        self.assertNotIn("DECODING → BUFFERING", text)
        self.assertIn("`SEEKING`, `COMPLETED` or `SHUTDOWN`", text)
        self.assertIn("zoom clear", text, "zoom pop removes only the last range")
        self.assertIn("Dropping audio packets", text)
        self.assertIn("MDSM::StateChange", text)

    def test_spec_check_trusts_dom_and_css_spec_hosts(self):
        text = self.read("spec-check/SKILL.md")
        self.assertIn("`*.spec.whatwg.org`", text)
        self.assertIn("`drafts.csswg.org`", text)
        self.assertNotIn("--define -l", text, "searchfox-cli --define takes the symbol as its argument")
        self.assertNotIn("WebKit searchfox context", text, "searchfox-cli cannot search WebKit")
        self.assertNotIn("and `github.com` only for", text, "GitHub must be limited to named organizations")

    def test_review_paths_trust_dom_and_css_spec_hosts(self):
        for rel in ("skills/review/SKILL.md", "agents/firefox-review-aspect.md"):
            text = (ROOT / rel).read_text(encoding="utf-8")
            self.assertIn("`*.spec.whatwg.org`", text, rel)
            self.assertIn("`drafts.csswg.org`", text, rel)

    def test_check_log_history_path_cannot_break_the_quote(self):
        text = self.read("check-log/SKILL.md")
        validate = text[text.index("## 0. Validate"):text.index("## 1. Read")]
        self.assertIn("Must not contain quotes", validate)
        self.assertNotIn("DRM license not found", text)


if __name__ == "__main__":
    unittest.main()
