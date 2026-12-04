"""The v2 skill set: small, boilerplate-free, and still readable by `rein role`.

Skills are re-read on every turn of the session that loads them, so their size
is a cost, not a style choice. And every one of them is a plain markdown file
the `rein` CLI (on PATH since v2) can be called from directly -- the `$R`
path-resolution block and the `rein event` call were scaffolding for a world
where the binary had to be hunted for and every invocation was recorded.
"""

from __future__ import annotations

import glob
import os
import sys
import unittest

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PLUGIN = os.path.join(REPO, "plugins", "rein")
SKILLS = os.path.join(PLUGIN, "skills")
sys.path.insert(0, os.path.join(PLUGIN, "lib"))

import roles  # noqa: E402

# quick: +70 for the watch that relays a quick agent's questions and startup stalls.
# rein-plan: +10 for the `Gate config:` field the guard requires to change gate config.
# ship: +20 for offering `rein done --push`.
# rein-plan: +15 for showing the owner plan-check's warnings (a plan root in a temp dir).
# ship: +25 for the temp-root refusal and --allow-temp-root.
# quick: +30 for relaying the agent's REPORT and `rein quick allow-config`.
# rein-plan: +15 for the optional `Gate: full` field (a task gate's scope comes from its criterion).
# rein-plan: +30 for `Paths:`, which lets ship run independent tasks of one repo in lanes.
# rein-plan: +15 for deferring a Verification's candidate-level commands to one run per repo.
BUDGETS = {"rein-plan": 805, "rein-ship": 485, "rein-answer": 220, "rein-quick": 350, "rein-discover": 500}


def _skill_files() -> list:
    return sorted(glob.glob(os.path.join(SKILLS, "*", "SKILL.md")))


def _read(path: str) -> str:
    with open(path, encoding="utf-8") as fh:
        return fh.read()


class TestSkillBudget(unittest.TestCase):
    def test_skill_set(self):
        names = {os.path.basename(os.path.dirname(p)) for p in _skill_files()}
        self.assertEqual(names, {"rein-plan", "rein-discover", "rein-audit", "rein-role", "rein-ship", "rein-answer", "rein-quick"})

    def test_word_budgets(self):
        for name, limit in BUDGETS.items():
            words = len(_read(os.path.join(SKILLS, name, "SKILL.md")).split())
            self.assertLessEqual(words, limit, f"{name} is {words} words, budget {limit}")

    def test_no_event_or_path_boilerplate(self):
        files = _skill_files()
        self.assertEqual(len(files), 7, "the sweep must cover every skill")
        for path in files:
            text = _read(path)
            for banned in ("rein event", "plugins/cache", '"$R"', "$R="):
                self.assertNotIn(banned, text, f"{os.path.relpath(path, REPO)} still has {banned!r}")

    def test_no_retired_command_is_referenced(self):
        retired = ("rein-apply", "rein-step", "rein-linear", "rein-setup", "loop.js",
                   "rein dashboard", "rein backlog")
        for path in _skill_files():
            text = _read(path)
            for word in retired:
                self.assertNotIn(word, text, f"{os.path.relpath(path, REPO)} mentions {word!r}")

    def test_frontmatter_is_present(self):
        for path in _skill_files():
            text = _read(path)
            self.assertTrue(text.startswith("---\nname: "), path)
            self.assertIn("\ndescription: ", text.split("\n---", 2)[0], path)

    def test_roles_still_parse(self):
        for role in ("implementer", "reviewer", "planner"):
            result = roles.profile(role, PLUGIN)
            self.assertTrue(result["ok"], result["error"])
            self.assertTrue(result["text"].strip())

    def test_audit_round_cap_matches_the_spec(self):
        text = _read(os.path.join(SKILLS, "rein-audit", "SKILL.md"))
        self.assertNotIn("3 rounds", text)
        self.assertIn("2 rounds", text)
        self.assertNotIn("verifyPolicy", text)
        self.assertNotIn("Verify-phase", text)

    def test_ship_and_plan_pass_the_change_and_root(self):
        ship = _read(os.path.join(SKILLS, "rein-ship", "SKILL.md"))
        self.assertIn("rein tasks <root> --change <change>", ship)
        self.assertIn("rein ship <change> --root <root> --detach", ship)
        self.assertIn("BACKGROUND", ship)  # the watcher runs there, never the loop
        self.assertIn("/rein:rein-ship", ship)
        plan = _read(os.path.join(SKILLS, "rein-plan", "SKILL.md"))
        self.assertIn("rein tasks <root> --change <c>", plan)
        self.assertIn("/rein:rein-ship", plan)

    def test_ship_runs_the_cli_and_never_edits(self):
        text = _read(os.path.join(SKILLS, "rein-ship", "SKILL.md"))
        self.assertIn("rein ship", text)
        self.assertIn("decision gate", text)
        self.assertIn("Orca", text)
        self.assertNotIn("close this session", text)
        self.assertIn("never run the loop", text)

    def test_ship_offers_to_push_the_plan_archive(self):
        # `rein done` never pushes by default; the owner had to push the archive commit by hand.
        text = _read(os.path.join(SKILLS, "rein-ship", "SKILL.md"))
        self.assertIn("rein done <change> --root <root> --push", text)

    def test_ship_keeps_the_owner_in_the_session_with_a_watcher(self):
        text = _read(os.path.join(SKILLS, "rein-ship", "SKILL.md"))
        self.assertIn("rein watch <change> --root <root>", text)
        self.assertIn("BACKGROUND", text)
        for marker in ("QUESTION", "FINISHED", "STOPPED"):
            self.assertIn(marker, text)
        self.assertIn('rein answer <change> "<text>" --gate <id> --root <root>', text)
        self.assertIn("PENDING", text)
        self.assertIn("ALL", text)
        self.assertIn("exit 2", text)
        self.assertIn("--skip", text)
        self.assertIn("¿qué me pregunta rein?", text)
        self.assertIn("--agent codex", text)  # the agent-flag mapping stays
        self.assertIn("rein ship <change>", text)
        self.assertIn("rein done <change> --root <root>", text)
        for forbidden in ("pushes", "merges"):
            self.assertIn(forbidden, text)

    def test_plan_limits_human_review_to_owner_decisions(self):
        text = _read(os.path.join(SKILLS, "rein-plan", "SKILL.md"))
        self.assertIn("at most 2 per change", text)
        self.assertIn("never for technical work", text)

    def test_ship_waits_without_spending_model_turns(self):
        text = _read(os.path.join(SKILLS, "rein-ship", "SKILL.md"))
        watch = _read(os.path.join(PLUGIN, "SHIP-WATCH.md"))
        for doc in (text, watch, _read(os.path.join(PLUGIN, "PROVIDERS.md"))):
            self.assertNotIn("--timeout 60", doc)
            self.assertIn("rein watch <change> --root <root>", doc)
        for old in ("repeat step 3 immediately", "Keep this agent turn active"):
            self.assertNotIn(old, text)
        # A wake is used only where the tool promises it; otherwise the run stays detached.
        self.assertIn("itself promises", text)
        self.assertIn("Never claim a wake the tool does not promise", text)
        self.assertIn("nothing will wake", text)
        self.assertIn("Never loop on it", watch)

    def test_answer_mentions_the_ship_watcher(self):
        text = _read(os.path.join(SKILLS, "rein-answer", "SKILL.md"))
        self.assertIn("watcher", text.split("\n# /rein-answer", 1)[1][:400])

    def test_answer_runs_the_cli_and_never_invents(self):
        text = _read(os.path.join(SKILLS, "rein-answer", "SKILL.md"))
        self.assertIn("rein answer", text)
        self.assertIn("--gate", text)
        self.assertIn("never invents an answer", text)
        for trigger in ("qué me pregunta rein", "responde a rein", "answer the gate", "pending questions"):
            self.assertIn(trigger, text)

    def test_quick_runs_the_cli_and_never_edits(self):
        text = _read(os.path.join(SKILLS, "rein-quick", "SKILL.md"))
        self.assertIn("rein quick", text)
        self.assertIn("/rein:rein-plan", text)
        self.assertIn("never retry", text)
        self.assertIn("rein quick close", text)
        self.assertIn("está done", text)
        for trigger in ("tarea rápida", "arréglalo rápido", "cambio rápido", "quick task", "/rein-quick"):
            self.assertIn(trigger, text)


if __name__ == "__main__":
    unittest.main()
