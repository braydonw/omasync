"""Saved app names, unmanaged launchers, the plan note, and Bash completion."""

import json
import subprocess
import tomllib
import unittest
from pathlib import Path

import test_omasync

ROOT = Path(__file__).resolve().parents[1]
CLI = ROOT / "bin/omasync"
SHORTCUT = "[Desktop Entry]\nType=Application\nName={0}\nExec={1}\nIcon={2}\n"


class AppNameTests(unittest.TestCase):
    cmd = test_omasync.Omasync.cmd
    cli = test_omasync.Omasync.cli
    py = test_omasync.Omasync.py
    write = test_omasync.Omasync.write
    fake_pacman = test_omasync.Omasync.fake_pacman

    def setUp(self):
        test_omasync.Omasync.setUp(self)
        self.config = self.write(".config/omasync/config.toml", "version = 1\n")
        self.fake_pacman(
            installed={"quill": "quill-editor", "quill-editor": "quill-editor", "ember": "ember"},
            repository={"sketch": "sketch-bin", "sketch-bin": "sketch-bin", "mica": "mica"},
        )

    def remember(self, *args, fail=False):
        """Check that the preview and the real command agree, then return the saved name."""
        before = self.config.read_text()
        preview = self.cli("--dry-run", "apps", "remember", *args, fail=fail)
        self.assertEqual(self.config.read_text(), before)
        result = self.cli("apps", "remember", *args, fail=fail)
        if fail:
            self.assertEqual(self.config.read_text(), before)
            self.assertEqual(preview["failure"], result["failure"])
            return result["failure"]
        return preview["name"]

    def saved(self, group):
        return tomllib.loads(self.config.read_text()).get("apps", {}).get(group, [])

    def shortcut(self, title, command, icon="sample"):
        self.write(f".local/share/applications/{title}.desktop", SHORTCUT.format(title, command, icon))

    def test_the_real_package_name_is_saved(self):
        for typed, real in (("quill", "quill-editor"), ("Ember", "ember"), ("sketch", "sketch-bin")):
            self.assertEqual(self.remember(typed, "install"), real)
            self.assertIn(real, self.saved("install"))
            self.assertNotIn(typed, self.saved("install"))
        self.assertEqual(self.remember("sketch", "packages"), "sketch-bin")
        self.assertEqual(self.saved("packages"), ["sketch-bin"])
        # This one is installed, but it did not come from a repository.
        self.assertIn("remember quill-editor aur", self.remember("quill", "packages", fail=True))

    def test_unknown_names_need_an_explicit_aur_choice(self):
        for action in ("install", "packages"):
            self.assertIn("apps remember nowhere aur", self.remember("nowhere", action, fail=True))
        for action in ("remove", "ignore"):
            self.assertIn("Check the spelling", self.remember("nowhere", action, fail=True))
        self.assertEqual(self.remember("nowhere", "aur"), "nowhere")
        self.assertEqual(self.saved("aur"), ["nowhere"])
        # A saved name can always be cleared, even when nothing else knows it.
        self.remember("nowhere", "forget")
        self.assertEqual(self.saved("aur"), [])
        self.config.write_text('[apps]\naur = ["nowhere"]\n[sample]\nkey = 1\n')
        self.cli("apps", fail=True)  # Even when the rest of the file does not load.
        self.assertEqual(self.remember("nowhere", "forget"), "nowhere")

    def test_a_known_aur_package_can_be_excluded_when_it_is_not_installed(self):
        self.remember("nowhere", "aur")
        self.assertEqual(self.remember("nowhere", "remove"), "nowhere")
        self.assertEqual((self.saved("aur"), self.saved("remove")), ([], ["nowhere"]))
        self.write(".local/state/omasync/aur.json", '["elsewhere"]')
        self.assertEqual(self.remember("elsewhere", "ignore"), "elsewhere")

    def test_an_exact_package_name_wins_over_a_loose_search_match(self):
        self.fake_pacman(
            installed={"example-quill-bin": "example-quill-bin"},
            repository={"quill": "quill", "quill-desktop": "quill-desktop"},
        )
        code = """
import apps
row = dict(name="example-quill-bin", display_name="Example", search_aliases=["quill", "pen"],
    route=[], installer_kind="package", installed=True)
apps.enriched_catalog = lambda: {}
assert apps.find_app([row], "quill")["name"] == "quill"
assert apps.find_app([row], "pen") is row
assert apps.find_app([row], "example") is row
"""
        self.py(code)

    def test_install_remove_and_remember_agree_on_an_exact_name(self):
        self.fake_pacman(
            installed={"lumen": "lumen"}, repository={k: k for k in ("lumen", "mica", "vellum")}
        )
        for title in ("Mica", "Vellum", "VELLUM"):
            self.shortcut(title, "omarchy-launch-webapp https://sample.example/", "web-browser")
        preview = self.cli("--dry-run", "apps", "remember", "Mica", "install")
        self.assertEqual((preview["action"], preview["name"]), ("launcher-remember", "Mica"))
        self.assertIn("Only packages", self.remember("Mica", "packages", fail=True))
        for name in ("mica", "vellum"):  # Beats one shortcut, and settles a tie between two.
            self.assertEqual(self.remember(name, "install"), name)
            self.assertEqual(
                self.cli("--dry-run", "apps", "install", name), ["omarchy", "pkg", "add", name]
            )

    def test_a_displayed_name_wins_for_every_action(self):
        code = """
import apps
apps.enriched_catalog = lambda: {}
apps.defaults = lambda: set()
apps.run = lambda *a, **kw: "lumen" if a[:2] == ("pacman", "-Qq") else ""
row = dict(name="dev-lumen", display_name="Lumen (mise)", search_aliases=["lumen"],
    route=["dev-env", "lumen"], installer_kind="omarchy", installed=False)
assert apps.find_app([row], "lumen") is row
for action in ("install", "remove", "ignore", "forget"):
    assert apps.saved_name([row], "lumen", action) == "dev-lumen"
"""
        self.py(code)

    def test_a_name_that_several_packages_provide_is_refused(self):
        self.fake_pacman(
            repository={"runtime": ["rt-one", "rt-two"], "rt-one": "rt-one", "rt-two": "rt-two"}
        )
        for args in (("remember", "runtime", "install"), ("install", "runtime")):
            failure = self.cli("--dry-run", "apps", *args, fail=True)["failure"]
            self.assertIn("Use an exact name: rt-one, rt-two", failure)
        self.assertEqual(self.remember("rt-two", "install"), "rt-two")

    def test_a_provider_whose_name_means_another_app_is_saved_literally_or_refused(self):
        # Under apps.install, emacs means omarchy-emacs.
        self.fake_pacman(
            repository={"sample-editor": "emacs", "emacs": "emacs", "omarchy-emacs": "omarchy-emacs"}
        )
        failure = self.remember("sample-editor", "install", fail=True)
        self.assertIn("omasync apps remember sample-editor packages", failure)
        self.assertEqual(self.remember("sample-editor", "packages"), "emacs")
        plan = [(x["kind"], x["name"]) for x in self.cli("plan") if x["kind"] == "install"]
        self.assertEqual(plan, [("install", "emacs")])
        self.assertEqual(self.remember("sample-editor", "install"), "emacs")  # Already literal.
        self.assertEqual(self.saved("packages"), ["emacs"])
        self.remember("sample-editor", "forget")
        self.assertEqual(self.saved("packages"), [])
        for name in ("omarchy-emacs", "emacs"):  # Clearing the provider keeps the other app.
            self.config.write_text(f'[apps]\ninstall = ["{name}"]\n')
            self.remember("sample-editor", "forget")
            self.assertEqual(self.saved("install"), [name])
        # The same holds when the typed name is an Omarchy default, saved or not.
        self.fake_pacman(
            repository={"sample-editor": "emacs", "emacs": "emacs", "omarchy-emacs": "omarchy-emacs"},
            defaults=["sample-editor"],
        )
        for before, after in (('"emacs"', ["emacs"]), ('"emacs", "sample-editor"', ["emacs"])):
            self.config.write_text(f"[apps]\ninstall = [{before}]\n")
            self.remember("sample-editor", "forget")
            self.assertEqual(self.saved("install"), after)
        # A pin on this machine does not reach the other machines that read the shared file.
        local = self.write(".config/omasync/local.toml", '[apps]\npackages = ["emacs"]\n')
        self.config.write_text("version = 1\n")
        self.assertIn("packages", self.remember("sample-editor", "install", "shared", fail=True))
        self.assertEqual(self.remember("sample-editor", "install", "local"), "emacs")
        self.config.write_text('[apps]\ninstall = ["emacs"]\n')
        self.remember("sample-editor", "forget", "shared")
        self.assertEqual(self.saved("install"), ["emacs"])
        # A pin in the active profile is gone after a switch to another profile.
        self.write(".config/omasync/profiles/desk.toml", '[apps]\npackages = ["emacs"]\n')
        local.write_text('[machine]\nprofile = "desk"\n')
        self.config.write_text("version = 1\n")
        for action in ("install", "remove", "ignore"):
            failure = self.remember("sample-editor", action, "local", fail=True)
            self.assertIn(f"apps.{action} reads emacs as omarchy-emacs", failure)
        # A shared pin always reaches local settings.
        self.config.write_text('[apps]\npackages = ["emacs"]\n')
        for action in ("install", "remove", "ignore"):
            self.assertEqual(self.remember("sample-editor", action, "local"), "emacs")
        local.write_text('[apps]\nremove = ["emacs", "sample-editor"]\n')
        self.remember("sample-editor", "forget", "local")
        self.assertNotIn("emacs", local.read_text())

    def test_an_installed_package_named_like_another_app_is_not_saved_as_that_app(self):
        both = {"emacs": "emacs", "omarchy-emacs": "omarchy-emacs"}
        for installed in ({"emacs": "emacs"}, both, {}):
            self.fake_pacman(installed=installed, repository=both)
            self.config.write_text("version = 1\n")
            for scope, suffix in (("shared", ""), ("local", " local")):
                failure = self.remember("emacs", "install", scope, fail=True)
                self.assertIn("apps.install reads emacs as omarchy-emacs", failure)
                self.assertIn(f"omasync apps remember emacs packages{suffix}.", failure)
            for action in ("remove", "ignore"):
                failure = self.remember("emacs", action, fail=True)
                self.assertIn(f"apps.{action} reads emacs as omarchy-emacs", failure)
                self.assertNotIn("apps remember", failure)
            self.assertEqual(self.remember("emacs", "packages"), "emacs")
            plan = [x["name"] for x in self.cli("plan") if x["kind"] == "install"]
            self.assertEqual(plan, [] if installed else ["emacs"])
            self.assertEqual(self.remember("emacs", "install"), "emacs")  # Already literal.
            self.assertEqual((self.saved("packages"), self.saved("install")), (["emacs"], []))
        # Following the hint also repairs a choice that an older version saved.
        self.fake_pacman(installed={"emacs": "emacs"}, repository=both)
        self.config.write_text('[apps]\ninstall = ["emacs"]\n')
        self.remember("emacs", "install", fail=True)
        self.remember("emacs", "packages")
        self.assertEqual((self.saved("packages"), self.saved("install")), (["emacs"], []))
        self.assertEqual([x for x in self.cli("plan") if x["kind"] == "install"], [])
        self.remember("emacs", "forget")
        self.assertEqual((self.saved("packages"), self.saved("install")), ([], []))

    def test_a_pin_in_another_file_keeps_its_meaning(self):
        both = {"emacs": "emacs", "omarchy-emacs": "omarchy-emacs"}
        self.fake_pacman(installed={"emacs": "emacs"}, repository=both)
        local = self.write(".config/omasync/local.toml", "")
        self.config.write_text('[apps]\npackages = ["emacs"]\n')
        for action in ("remove", "ignore"):  # A shared pin always reaches local settings.
            self.assertEqual(self.remember("emacs", action, "local"), "emacs")
            self.assertEqual(tomllib.loads(local.read_text())["apps"][action], ["emacs"])
        # A local choice to install still means this package after the shared pin is gone.
        self.assertEqual(self.remember("emacs", "install", "local"), "emacs")
        self.assertEqual(tomllib.loads(local.read_text())["apps"]["packages"], ["emacs"])
        self.remember("emacs", "forget", "shared")
        self.assertEqual([x for x in self.cli("plan") if x["kind"] == "install"], [])
        # A pin in the active profile is gone after a switch to another profile.
        self.write(".config/omasync/profiles/desk.toml", '[apps]\npackages = ["emacs"]\n')
        local.write_text('[machine]\nprofile = "desk"\n')
        for action in ("install", "remove", "ignore"):
            failure = self.remember("emacs", action, "local", fail=True)
            self.assertIn(f"apps.{action} reads emacs as omarchy-emacs", failure)

    def test_a_local_choice_keeps_its_package_after_the_shared_pin_is_gone(self):
        self.check_choice_without_a_pin("local", ".config/omasync/local.toml")

    def test_a_profile_choice_keeps_its_package_after_the_shared_pin_is_gone(self):
        self.check_choice_without_a_pin("desk", ".config/omasync/profiles/desk.toml")

    def check_choice_without_a_pin(self, scope, path):
        both = {"emacs": "emacs", "omarchy-emacs": "omarchy-emacs"}
        self.fake_pacman(installed=both, repository=both)
        local = self.write(".config/omasync/local.toml", "")
        self.write(".config/omasync/profiles/desk.toml", "version = 1\n")
        file = self.write(path, "version = 1\n")
        local.write_text('[machine]\nprofile = "desk"\n')
        for action, expected in (("remove", [("remove", "emacs")]), ("ignore", [])):
            self.config.write_text('[apps]\npackages = ["emacs"]\n')
            self.assertEqual(self.remember("emacs", action, scope), "emacs")
            table = tomllib.loads(file.read_text())["apps"]
            self.assertEqual((table[action], table["exact"]), (["emacs"], ["emacs"]))
            self.assertEqual(self.removals(), expected)
            self.remember("emacs", "forget", "shared")
            self.assertEqual(self.removals(), expected)
            # The ignored package stays out of the unmanaged list, and the other app is in it.
            unmanaged = {r["name"] for r in self.cli("apps", "unmanaged")}
            self.assertIn("omarchy-emacs", unmanaged)
            self.assertNotIn("emacs", unmanaged)
            # The choice can still change without the shared entry.
            other = "remove" if action == "ignore" else "ignore"
            self.assertEqual(self.remember("emacs", other, scope), "emacs")
            self.assertEqual(self.remember("emacs", "install", scope), "emacs")
            self.assertEqual(self.removals(), [])
            self.assertEqual(self.remember("omarchy-emacs", "remove", scope), "omarchy-emacs")
            self.assertEqual(self.removals(), [("remove", "omarchy-emacs")])
            self.remember("omarchy-emacs", "forget", scope)
            self.assertEqual(self.remember("emacs", action, scope), "emacs")
            self.assertEqual(self.removals(), expected)
        # Clearing the choice clears its mark, and the name means the other app again.
        self.remember("emacs", "forget", scope)
        self.assertNotIn("exact", tomllib.loads(file.read_text())["apps"])
        self.assertIn("aliases", self.refused("emacs", "remove", scope))

    def removals(self):
        return [(x["kind"], x["name"]) for x in self.cli("plan")]

    def refused(self, name, action, scope):
        return self.py(f"""
import configuration as c
try:
    c.remember({name!r}, {action!r}, {scope!r})
except ValueError as exc:
    print(exc)
else:
    raise AssertionError("saved")
""")

    def test_an_exact_mark_covers_every_short_name_in_its_own_file_only(self):
        self.py("""
import apps, configuration as c
c.LOCAL.parent.mkdir(parents=True, exist_ok=True)
names = sorted(apps.PACKAGE_ALIASES)
# Herdr is not a package, so the plan never removes it with pacman.
others = sorted(set(apps.PACKAGE_ALIASES.values()) - {"ai-herdr-desktop"})
every = sorted({*names, *others})
apps.enriched_catalog = lambda: {}
apps.launchers = lambda: set()
apps.defaults = lambda: set()
apps.run = lambda *a, **kw: (
    "\\n".join(f"{x} 1.0" for x in every) if a[:2] == ("pacman", "-Q")
    else "\\n".join(every) if a[:2] == ("pacman", "-Qqe")
    else a[-1] if a[:2] == ("pacman", "-Qq") and a[-1] in every else "")
def plan(shared, local):
    c.SHARED.write_text(shared)
    c.LOCAL.write_text(local)
    conf, prov = c.config_with_provenance()
    ops = sorted((o["kind"], o["name"]) for o in c.operations(conf, provenance=prov))
    plain = sorted((o["kind"], o["name"]) for o in c.operations(conf))
    assert ops == plain, (ops, plain)
    return [name for kind, name in ops if kind == "remove"]
listed = str(names).replace("'", '"')
unmarked = f"[apps]\\nremove = {listed}\\n"
marked = f"{unmarked}exact = {listed}\\n"
# An unmarked name still means the other app, and a marked one means the package itself.
assert plan("", unmarked) == others
assert plan("", marked) == names
# A mark does not change what the same name means in another file, in either order.
assert plan(unmarked, marked) == every
assert plan(marked, unmarked) == every
ignored = marked.replace("remove", "ignore")
assert plan(unmarked, ignored) == others
assert plan(marked, unmarked.replace("remove", "ignore")) == names
# A later packages or aur entry does not change what an earlier file means by the name.
for group in ("packages", "aur"):
    pinned = f"[apps]\\n{group} = {listed}\\n"
    assert plan(unmarked, pinned) == others
    assert plan(unmarked.replace("remove", "ignore"), pinned) == []
# A later choice for the same package wins over a marked one.
assert plan(marked, ignored) == []
assert plan(marked, f"[apps]\\npackages = {listed}\\n") == []
for bad in ('exact = "emacs"', "exact = [1]", 'exact = ["a b"]'):
    try:
        plan("", f"[apps]\\n{bad}\\n")
    except ValueError:
        pass
    else:
        raise AssertionError(bad)
""")

    # Save settings for each layer, and return the plan and the rows that the details show.
    # The fake pacman never changes during one script, and starting it is slow, so ask it only once.
    LAYERS = """
import apps, configuration as c
real_run, answers = apps.run, {}
def run(*args, **options):
    key = repr((args, sorted(options.items())))
    if key not in answers:
        answers[key] = real_run(*args, **options)
    return answers[key]
apps.run = run
def check(shared="", desk="", local=""):
    tables = {c.SHARED: shared, c.layer("desk"): desk, c.LOCAL: local}
    for file, apps_table in tables.items():
        file.parent.mkdir(parents=True, exist_ok=True)
        machine = '[machine]\\nprofile = "desk"\\n' if file == c.LOCAL else ""
        file.write_text(machine + "[apps]\\n" + apps_table + "\\n")
    conf, prov = c.config_with_provenance()
    plan = sorted((o["kind"], o["name"]) for o in c.operations(conf, provenance=prov))
    return plan, {r["name"]: r for r in apps.inventory(conf, provenance=prov)}
"""

    def test_a_later_pin_keeps_an_earlier_choice_for_the_other_app(self):
        both = {"emacs": "emacs", "omarchy-emacs": "omarchy-emacs"}
        for installed, action, plan in (
            (both, "remove", [("remove", "omarchy-emacs")]),
            ({"emacs": "emacs"}, "install", [("install", "omarchy-emacs")]),
            (both, "ignore", []),
        ):
            self.fake_pacman(installed=installed, repository=both)
            self.py(f"""{self.LAYERS}
action, plan = {action!r}, {plan!r}
for group in ("packages", "aur"):
    pin = group + ' = ["emacs"]'
    for first, second in (("shared", "desk"), ("shared", "local"), ("desk", "local")):
        texts = {{first: action + ' = ["emacs"]', second: pin}}
        found, rows = check(**texts)
        assert found == plan, (texts, found)
        # The details name the same choices as the plan.
        app, package = rows["omarchy-emacs"], rows["emacs"]
        assert app["desired"] == ("" if action == "ignore" else action), (texts, app)
        saved = {{}} if action == "ignore" else {{first: action}}
        assert app["preference_actions"] == saved, (texts, app)
        assert package["desired"] == "install", (texts, package)
        assert package["preference_actions"] == {{second: "install"}}, (texts, package)
        conf, prov = c.config_with_provenance()
        unmanaged = {{r["name"] for r in apps.inventory(conf, "unmanaged", provenance=prov)}}
        assert not unmanaged & {{"emacs", "omarchy-emacs"}}, (texts, unmanaged)
    # A later file can still change the choice for either package.
    texts = {{"shared": action + ' = ["emacs"]', "desk": pin}}
    assert check(**texts, local='ignore = ["omarchy-emacs"]')[0] == []
    assert check(**texts, local='remove = ["emacs"]')[0] == sorted([*plan, ("remove", "emacs")])
""")

    def test_a_later_packages_entry_without_such_a_package_replaces_the_earlier_choice(self):
        # voxtype-bin provides voxtype, and no package is called voxtype, epic, or zen.
        real = {
            "voxtype": "voxtype-bin",
            "epic": "epic-games-launcher-bin",
            "zen": "zen-browser-bin",
        }
        installed = {name: name for name in real.values()}
        repository = {**installed, "voxtype": "voxtype-bin", "zen": "sample-zen"}
        self.fake_pacman(installed={**installed, "voxtype": "voxtype-bin"}, repository=repository)
        self.py(f"""{self.LAYERS}
for short, real in {real!r}.items():
    pin = f'packages = ["{{short}}"]'
    for action in ("remove", "install", "ignore"):
        earlier = f'{{action}} = ["{{short}}"]'
        for texts in (dict(shared=earlier), dict(desk=earlier), dict(shared=earlier, desk=pin)):
            plan, rows = check(**texts, local=pin)
            assert plan == [("install", short)], (texts, plan)
            # The details show the earlier choice as replaced, where it can be cleared.
            saved = {{scope: "install" if text == pin else action for scope, text in texts.items()}}
            assert rows[short]["preference_actions"] == {{**saved, "local": "install"}}, (texts, rows[short])
            assert rows[real]["preference_actions"] == {{}}, (texts, rows[real])
        # A third file cannot bring the replaced choice back.
        for last in ("ignore", "remove"):
            assert check(earlier, pin, f'{{last}} = ["{{short}}"]')[0] == [], (earlier, last)
    # Only the choice in effect is replaced. A full name keeps its own, and so do the details.
    for middle, left, actions, below in (
        (f'install = ["{{real}}"]', [("install", short)], {{"shared": "remove", "desk": "install"}}, ""),
        (f'aur = ["{{short}}"]', [("install", short), ("remove", real)], {{"shared": "remove"}}, "install"),
        (
            f'ignore = ["{{short}}"]\\nexact = ["{{short}}"]',
            [("install", short), ("remove", real)],
            {{"shared": "remove"}},
            "ignore",
        ),
    ):
        earlier = f'remove = ["{{short}}"]'
        plan, rows = check(earlier, middle, pin)
        assert plan == left, (middle, plan)
        assert rows[real]["preference_actions"] == actions, (middle, rows[real])
        assert "shared" not in rows[short]["preference_actions"], (middle, rows[short])
        assert rows[short]["inherited_action"] == below, (middle, rows[short])
        # Clearing the local entry changes nothing for the app.
        after, _ = check(earlier, middle)
        assert [x for x in after if x[1] == real] == [x for x in left if x[1] == real], after
    plan, rows = check(f'install = ["{{real}}"]', f'remove = ["{{short}}"]', pin)
    assert plan == [("install", short)], plan
    assert rows[real]["preference_actions"] == {{"shared": "install"}}, rows[real]
    assert rows[short]["preference_actions"] == {{"desk": "remove", "local": "install"}}, rows[short]
    # Clearing an entry does not reveal a choice that the full name overrides in this or a later file.
    for last in ("install", "remove", "ignore"):
        _, rows = check(f'remove = ["{{short}}"]', pin, f'{{last}} = ["{{real}}"]')
        row = rows[short]
        assert (row["preference_scope"], row["inherited_action"]) == ("desk", ""), (last, row)
    for own in (f'packages = ["{{short}}", "{{real}}"]', f'{{pin}}\\nignore = ["{{real}}"]'):
        plan, rows = check(shared=f'remove = ["{{short}}"]', local=own)
        assert plan == [("install", short)], (own, plan)
        row = rows[short]
        assert (row["preference_scope"], row["inherited_action"]) == ("local", ""), (own, row)
    # Nor one that an entry in between had already overridden.
    own = f'packages = ["{{short}}", "{{real}}"]'
    _, rows = check(f'remove = ["{{real}}"]', f'install = ["{{short}}"]', own)
    assert rows[real]["preference_actions"] == {{"shared": "remove", "local": "install"}}, rows[real]
    assert rows[real]["inherited_action"] == "", rows[real]
    _, rows = check(f'remove = ["{{short}}"]', pin, pin)
    assert rows[short]["inherited_scope"] == "desk", rows[short]
    # A spelled out name and an AUR entry always mean one exact package.
    for earlier, later in ((real, "packages"), (real, "aur"), (short, "aur")):
        plan, _ = check(shared=f'remove = ["{{earlier}}"]', local=f'{{later}} = ["{{short}}"]')
        assert plan == [("install", short), ("remove", real)], plan
""")

    def test_an_unreadable_database_never_adds_a_removal(self):
        self.fake_pacman(installed={"omarchy-emacs": "omarchy-emacs"}, repository={"emacs": "emacs"})
        self.py(f"""{self.LAYERS}
import subprocess
saved = dict(shared='remove = ["emacs"]', local='packages = ["emacs"]')
assert check(**saved)[0] == [("install", "emacs"), ("remove", "omarchy-emacs")]
for problem in (ValueError("broken"), OSError("missing"), subprocess.TimeoutExpired("pacman", 1)):
    def fail(name):
        raise problem
    apps.pacman_sync_lookup = fail
    plan, rows = check(**saved)
    assert plan == [("install", "emacs")], plan
    assert rows["emacs"]["preference_actions"] == {{"shared": "remove", "local": "install"}}
""")

    def test_a_marked_name_is_found_when_no_list_shows_the_package(self):
        both = {"emacs": "emacs", "omarchy-emacs": "omarchy-emacs"}
        self.fake_pacman(installed=both, repository=both, explicit=["omarchy-emacs"])
        for clear in (False, True):  # With the shared pin, and with only the mark.
            local = self.write(".config/omasync/local.toml", "")
            self.config.write_text('[apps]\npackages = ["emacs"]\n')
            self.remember("emacs", "ignore", "local")
            if clear:
                self.remember("emacs", "forget", "shared")
            self.assertEqual(self.remember("emacs", "remove", "local"), "emacs")
            self.assertEqual(tomllib.loads(local.read_text())["apps"]["remove"], ["emacs"])
            self.assertEqual(self.removals(), [("remove", "emacs")])

    def test_clearing_a_pin_keeps_choices_from_an_older_version(self):
        both = {"emacs": "emacs", "omarchy-emacs": "omarchy-emacs"}
        self.fake_pacman(installed=both, repository=both)
        older = '[apps]\nremove = ["emacs", "chrome"]\n'
        pinned = '[apps]\npackages = ["emacs"]\n'
        machine = '[machine]\nprofile = "desk"\n\n'
        local = self.write(".config/omasync/local.toml", "")
        desk = self.write(".config/omasync/profiles/desk.toml", "")
        self.write(".config/omasync/profiles/broken.toml", "[apps\n")  # Not in use.
        for start, file, scope in (
            (("", pinned, older), local, "desk"),
            ((pinned, "", older), local, "shared"),
            ((pinned, older, ""), desk, "shared"),
        ):
            for path, text in zip((self.config, desk, local), start):
                path.write_text((machine if path == local else "") + text)
            self.assertEqual(self.removals(), [("remove", "emacs")])
            self.cli("--dry-run", "apps", "remember", "emacs", "forget", scope)
            self.assertNotIn("exact", file.read_text())
            self.cli("apps", "remember", "emacs", "forget", scope)
            self.assertEqual(self.removals(), [("remove", "emacs")])
            # Only the name that lost its pin is marked.
            self.assertEqual(tomllib.loads(file.read_text())["apps"]["exact"], ["emacs"])

    def test_a_pull_that_drops_a_pin_keeps_the_package(self):
        both = {"emacs": "emacs", "omarchy-emacs": "omarchy-emacs"}
        self.fake_pacman(installed=both, repository=both)
        remote, other = self.base / "origin", self.base / "laptop"
        self.cmd("git", "init", "--bare", "-b", "main", remote)
        self.cmd("git", "--git-dir", self.repo, "remote", "add", "origin", remote)
        local = self.write(".config/omasync/local.toml", "")
        desk = self.write(".config/omasync/profiles/desk.toml", "version = 1\n")
        self.config.write_text('[apps]\npackages = ["emacs"]\n')
        self.cli("add", ".config/omasync/config.toml", ".config/omasync/profiles/desk.toml")
        self.cli("checkpoint", "Settings")
        self.cli("push", "--yes")
        self.cmd("git", "clone", remote, other)
        self.cmd("git", "-C", other, "config", "user.name", "Test")
        self.cmd("git", "-C", other, "config", "user.email", "test@example.invalid")
        shared = other / ".config/omasync/config.toml"

        def push(text):
            shared.write_text(text)
            self.cmd("git", "-C", other, "commit", "-am", "Settings")
            self.cmd("git", "-C", other, "push")
            self.cli("fetch")

        # Saved by this version, by an older one, and with settings that cannot be read after the pull.
        machine = '[machine]\nprofile = "desk"\n\n'
        older = machine + '[apps]\nremove = ["emacs"]\n'
        for text, pulled in ((machine, ""), (older, ""), (older, "[apps\n")):
            local.write_text(text)
            if text == machine:
                self.remember("emacs", "remove", "local")
                before = local.read_text()
            push(pulled or "version = 1\n")
            self.cli("pull", "--yes")
            self.assertEqual(tomllib.loads(local.read_text())["apps"]["exact"], ["emacs"])
            if text == machine:
                self.assertEqual(local.read_text(), before)
            push('[apps]\npackages = ["emacs"]\n' if pulled == "" else "version = 1\n")
            self.cli("pull", "--yes")
            self.assertEqual(self.removals(), [("remove", "emacs")])
        self.assertEqual(desk.read_text(), "version = 1\n")
        # A pull that keeps the pin changes no settings.
        push('[apps]\npackages = ["emacs"]\n')
        self.cli("pull", "--yes")
        local.write_text(older)
        push('# Note\n[apps]\npackages = ["emacs"]\n')
        self.cli("pull", "--yes")
        self.assertEqual(local.read_text(), older)
        # The preview lists the mark and saves nothing, and the mark is part of what was reviewed.
        push("version = 1\n")
        plan = self.cli("pull", "--dry-run")
        (note,) = plan["notes"]
        self.assertIn("adds emacs to apps.exact in ~/.config/omasync/local.toml", note)
        self.assertNotIn("_marks", plan)
        self.assertEqual(local.read_text(), older)
        self.assertIn("Note: Also adds emacs", self.cmd(CLI, "pull", "--dry-run"))
        pull = ("--yes", "--expect-review", plan["review_token"], "pull")
        local.write_text(machine)
        self.assertIn("changed after review", self.cli(*pull, fail=True)["failure"])
        local.write_text(older)
        self.cli(*pull)
        self.assertEqual(tomllib.loads(local.read_text())["apps"]["exact"], ["emacs"])
        push('[apps]\npackages = ["emacs"]\n')
        self.cli("pull", "--yes")
        # A file that Omasync cannot edit stops the pull before the name changes its meaning.
        inline = 'apps = {remove = ["emacs"]}\n'
        local.write_text(inline)
        push("version = 1\n")
        self.assertIn("Nothing was pulled", self.cli("pull", "--dry-run", fail=True)["failure"])
        failure = self.cli("pull", "--yes", fail=True)["failure"]
        self.assertIn("Nothing was pulled. It would change which app emacs means", failure)
        self.assertEqual(self.removals(), [("remove", "emacs")])
        for dry in ((), ("--dry-run",)):  # Clearing the entry here stops as well.
            failure = self.cli(*dry, "apps", "remember", "emacs", "forget", "shared", fail=True)
            self.assertIn("manually", failure["failure"])
        self.assertEqual((local.read_text(), self.removals()), (inline, [("remove", "emacs")]))
        local.write_text('apps = {remove = ["emacs"], exact = ["emacs"]}\n')
        self.cli("pull", "--yes")
        self.assertEqual(self.removals(), [("remove", "emacs")])
        push('[apps]\npackages = ["emacs"]\n')
        self.cli("pull", "--yes")
        # A tracked profile is marked too, which the returned status shows.
        local.write_text(machine)
        desk.write_text('[apps]\nremove = ["emacs"]\n')
        self.cli("checkpoint", "Desk")
        self.cli("push", "--yes")
        self.cmd("git", "-C", other, "pull")
        push("version = 1\n")
        status = self.cli("pull", "--yes")
        self.assertEqual([f["name"] for f in status["files"]], [".config/omasync/profiles/desk.toml"])
        self.assertEqual(self.removals(), [("remove", "emacs")])

    def test_a_large_pull_reads_every_settings_file(self):
        self.py("""
import configuration as c, repository
blobs = {f"{n:040x}": b"# %d\\n" % n + b"# sample\\n" * 55_000 for n in range(40)}
def read_blobs(oids, **kw):
    # Like the real one, leave out what does not fit in the total.
    kept, total = {}, 0
    for oid in oids:
        if total + len(blobs[oid]) <= repository.secret_scan.MAX_TOTAL_BYTES:
            kept[oid] = blobs[oid]
            total += len(blobs[oid])
    return dict(blobs=kept, missing=[], oversized=[], non_blob=[], aggregate_exceeded=len(kept) < len(oids))
repo = repository.Repo()
repo.read_blobs = read_blobs
items = [dict(path=f".config/omasync/profiles/p{n}.toml", status="M", new_oid=oid) for n, oid in enumerate(blobs)]
found = repo._incoming_settings([*items, dict(path=".config/omasync/config.toml", status="D", new_oid="0")])
assert found.pop(c.SHARED) is None
assert list(found.values()) == list(blobs.values())
""")

    def test_a_pull_marks_only_choices_it_did_not_bring(self):
        pin, older = '[apps]\npackages = ["emacs"]\n', '[apps]\nremove = ["emacs"]\n'
        local = self.write(".config/omasync/local.toml", "")
        desk = self.write(".config/omasync/profiles/desk.toml", "")
        machine = '[machine]\nprofile = "desk"\n'
        for desk_before, desk_after, own, marked in (
            # The pull changes ignore to remove, so remove is a new choice for the other app.
            (older.replace("remove", "ignore"), older, "", []),
            # So is a second list with the same name, even when the old one stays.
            (older.replace("remove", "ignore"), older + 'ignore = ["emacs"]\n', "", []),
            (
                older.replace("remove", "ignore"),
                'apps = {ignore = ["emacs"], remove = ["emacs"]}',
                "",
                [],
            ),
            # A broken profile does not hide what local settings rely on.
            ("[apps\n", "version = 1\n", older, [local]),
        ):
            self.config.write_text(pin)
            desk.write_text(desk_before)
            local.write_text(machine + own)
            self.py(f"""
import configuration as c
incoming = {{c.SHARED: b"version = 1", c.layer("desk"): {desk_after!r}.encode()}}
before = {{file: file.read_bytes() for file in (c.LOCAL, *incoming)}}
marks = c.pull_marks(incoming)
assert before == {{file: file.read_bytes() for file in before}}  # Planning saves nothing.
for file, data in incoming.items():
    file.write_bytes(data)
c.save_pull_marks(marks)
""")
            found = [p for p in (local, desk) if "exact" in p.read_text()]
            self.assertEqual(found, marked)
        # The pull can also delete a file, bring a name Omasync cannot use, or bring a broken file.
        self.config.write_text(pin)
        desk.write_text(older)
        local.write_text(machine + older)
        self.py("""
import configuration as c
desk, odd = c.layer("desk"), c.CONFIG / "profiles/desk copy.toml"
both = [(desk, ["emacs"]), (c.LOCAL, ["emacs"])]
assert c.pull_marks({c.SHARED: None, odd: b"version = 1"}) == both
assert c.pull_marks({c.SHARED: b"[apps"}) == both
assert c.pull_marks({c.SHARED: None, desk: None}) == both[1:]
assert c.pull_marks({desk: b"version = 1"}) == []
try:
    c.pull_marks({c.SHARED: None, desk: b'apps = {remove = ["emacs"]}'})
except ValueError as exc:
    assert "Nothing was pulled" in str(exc) and "on the machine that pushed" in str(exc), exc
else:
    raise AssertionError("planned a mark that cannot be saved")
# A full list cannot take another name.
full = 'remove = ["emacs"]\\nexact = ' + str([f"sample{n}" for n in range(500)]).replace("'", '"')
try:
    c.pull_marks({c.SHARED: None, desk: f"[apps]\\n{full}\\n".encode()})
except ValueError as exc:
    assert "cannot add that to apps.exact" in str(exc), exc
else:
    raise AssertionError("planned a list that the next plan refuses")
# A file that stops being editable during the pull does not keep the others from being marked.
desk.write_text('apps = {remove = ["emacs"]}')
try:
    c.save_pull_marks(both)
except ValueError as exc:
    assert "The pull finished" in str(exc) and "desk.toml before you apply" in str(exc), exc
else:
    raise AssertionError("hid the profile that it could not mark")
assert c.load(c.LOCAL)["apps"]["exact"] == ["emacs"]
""")

    def test_a_marked_name_is_never_saved_as_the_other_app(self):
        self.fake_pacman(repository={"omarchy-emacs": "omarchy-emacs"})
        self.config.write_text('[apps]\nremove = ["omarchy-emacs"]\n')
        local = self.write(
            ".config/omasync/local.toml", '[apps]\nignore = ["emacs"]\nexact = ["emacs"]\n'
        )
        before = local.read_text()
        failure = self.remember("emacs", "packages", "local", fail=True)
        self.assertIn("no app or repository package named emacs", failure)
        self.assertIn("omasync apps remember emacs aur local", failure)
        self.assertEqual(local.read_text(), before)

    def test_ignoring_a_failed_install_never_ignores_another_app(self):
        self.write(".config/omasync/profiles/desk.toml", '[apps]\npackages = ["emacs"]\n')
        local = self.write(".config/omasync/local.toml", "")
        for start in (
            '[machine]\nprofile = "desk"\n',
            '[apps]\npackages = ["emacs"]\n',
        ):
            local.write_text(start)
            self.py("""
import apps, configuration as c
def fail(*args):
    raise apps.InstallError("omarchy exited with 1")
apps.apply = fail
c.operations = lambda *a, **kw: [dict(kind="install", name="emacs", app={})]
c.refresh_custom_icons = lambda: None
before, asked = c.LOCAL.read_text(), []
def recover(key, error):
    asked.append(error)
    return "ignore" if len(asked) == 1 else "skip"
result = c.apply(None, lambda msg: None, lambda items: items, recover)
assert result["skipped"] == ["emacs"], result
assert len(asked) == 2 and "aliases omarchy-emacs" in asked[1], asked
assert c.LOCAL.read_text() == before
asked.clear()
def stop(key, error):
    asked.append(error)
    return "ignore" if len(asked) == 1 else "stop"
try:
    c.apply(None, lambda msg: None, lambda items: items, stop)
except apps.InstallError as exc:
    assert "exited with 1" in str(exc)
else:
    raise AssertionError("ignored failure without consent")
""")

    def test_names_known_from_the_aur_or_a_displayed_name(self):
        self.py("""
import apps
emacs = dict(name="omarchy-emacs", display_name="Emacs", search_aliases=["omarchy-emacs", "emacs"],
    route=["editor", "emacs"], installer_kind="omarchy", installed=False)
plain = dict(name="emacs", display_name="Emacs (pacman)", search_aliases=["emacs"], route=[],
    installer_kind="package", installed=True)
apps.enriched_catalog = lambda: {}
apps.defaults = lambda: set()
apps.run = lambda *a, **kw: ""
apps.pacman_sync_lookup = lambda key: (
    ("found", f"Name : {key}") if key in ("emacs", "omarchy-emacs") else ("not_found", ""))
apps.sync_db_findings = lambda: []
def refused(*args, **kw):
    try:
        apps.saved_name(*args, **kw)
    except ValueError as exc:
        return str(exc)
    raise AssertionError(args)
# The suggested command saves the same package that the refusal names.
for scope, command in (("shared", "emacs packages."), ("desk", "emacs packages desk.")):
    assert command in refused([emacs], "emacs", "install", known={"emacs"}, scope=scope)
assert apps.saved_name([emacs], "emacs", "packages", known={"emacs"}) == "emacs"
assert apps.saved_name([emacs], "emacs", "packages") == "omarchy-emacs"
# Clearing by displayed name clears the entry, and never another app's choice.
assert apps.saved_name([plain], "Emacs (pacman)", "forget", saved_in_scope={"emacs"}) == "emacs"
assert "Nothing is saved for the emacs package" in refused([plain], "Emacs (pacman)", "forget")
# A broken database cannot tell packages from aur, so it refuses instead of guessing.
apps.pacman_sync_lookup = lambda key: ("error", "broken")
apps.sync_db_findings = lambda: ["extra.db is missing"]
assert "omarchy-update" in refused([plain], "emacs", "install")
assert "Manage the emacs package directly" in refused([plain], "emacs", "remove")
assert apps.saved_name([plain], "emacs", "forget", saved_in_scope={"emacs"}) == "emacs"
assert "Nothing is saved for the emacs package" in refused([plain], "emacs", "forget")
""")

    def test_an_older_duplicate_entry_does_not_mark_the_other_app(self):
        self.config.write_text('[apps]\ninstall = ["emacs"]\npackages = ["emacs"]\n')
        self.py("""
import configuration as c
prov = c.config_with_provenance()[1]
assert "omarchy-emacs" not in prov and prov["emacs"]["literal"], prov
""")
        # It does not replace a choice for the other app either.
        both = {"emacs": "emacs", "omarchy-emacs": "omarchy-emacs"}
        self.fake_pacman(installed=both, repository=both)
        duplicate = 'install = ["emacs"]\npackages = ["emacs"]\n'
        local = self.write(".config/omasync/local.toml", "")
        for shared, here in (("", duplicate), (duplicate, "")):
            self.config.write_text(f'[apps]\nremove = ["omarchy-emacs"]\n{shared}')
            local.write_text(f"[apps]\n{here}")
            plan = [(x["kind"], x["name"]) for x in self.cli("plan")]
            self.assertEqual(plan, [("remove", "omarchy-emacs")])

    def test_clearing_an_unsaved_package_keeps_the_other_app(self):
        for name, other, recorded in (("emacs", "omarchy-emacs", "[]"), ("hex", "hex-bin", '["hex"]')):
            self.fake_pacman(installed={name: name}, repository={other: other})
            self.write(".local/state/omasync/aur.json", recorded)
            self.config.write_text(f'[apps]\ninstall = ["{other}"]\n')
            failure = self.remember(name, "forget", fail=True)
            self.assertIn(f"Nothing is saved for the {name} package", failure)
            self.assertEqual(self.saved("install"), [other])
            self.remember(other, "forget")
            self.assertEqual(self.saved("install"), [])

    def test_an_aur_package_named_like_another_app_points_to_the_aur_choice(self):
        self.fake_pacman(installed={"hex": "hex"}, repository={"hex-bin": "hex-bin"})
        for recorded in ("[]", '["hex"]'):  # Installed by the user, or by Omasync.
            self.write(".local/state/omasync/aur.json", recorded)
            self.config.write_text("version = 1\n")
            failure = self.remember("hex", "install", fail=True)
            self.assertIn("apps.install reads hex as hex-bin", failure)
            self.assertIn("omasync apps remember hex aur", failure)
            for action in ("remove", "ignore"):
                self.assertIn("reads hex as hex-bin", self.remember("hex", action, fail=True))
            self.config.write_text('[apps]\ninstall = ["hex"]\n')  # Saved by an older version.
            self.assertEqual(self.remember("hex", "aur"), "hex")
            self.assertEqual(self.cli("plan"), [])
            self.assertEqual(self.remember("hex", "install"), "hex")  # Already literal.
            self.assertEqual((self.saved("aur"), self.saved("install")), (["hex"], []))
            self.remember("hex", "forget")
            self.assertEqual(self.saved("aur"), [])

    def test_a_broken_database_refuses_guesses_but_not_listed_names(self):
        code = """
import apps
apps.enriched_catalog = lambda: {}
apps.defaults = lambda: {"sketch", "nodejs"}
apps.run = lambda *a, **kw: "nodejs-lts-jod" if a == ("pacman", "-Qq", "--", "nodejs") else ""
apps.pacman_sync_lookup = lambda key: ("error", "broken")
apps.sync_db_findings = lambda: ["extra.db is missing"]
def row(name, label, **kw):
    return dict(dict(name=name, display_name=label, search_aliases=["quill"], route=[],
        installer_kind="package", installed=False), **kw)
loose = row("example", "Example")
default = row("sketch", "Sketch App", default=True)
web = row("launcher:Docs", "Docs", app_type="web")
node = row("nodejs-lts-jod", "Node.js", search_aliases=["nodejs"], default=True, installed=True)
rows = [loose, default, web, node]
for bad in ("quill", "docs"):
    try:
        apps.find_app(rows, bad)
    except ValueError as exc:
        assert "omarchy-update" in str(exc), (bad, exc)
    else:
        raise AssertionError(f"guessed from {bad}")
for args in (("nodejs", "install"), ("sketch", "forget")):
    try:
        apps.saved_name(rows, *args)
    except ValueError as exc:
        assert "omarchy-update" in str(exc), (args, exc)
    else:
        raise AssertionError(f"guessed for {args}")
# Clearing by displayed name still works when the resolved name is directly saved in the scope.
assert apps.saved_name(rows, "Sketch App", "forget", saved_in_scope={"sketch"}) == "sketch"
assert apps.saved_name(rows, "sketch", "remove") == "sketch"
assert apps.saved_name(rows, "Docs", "install") == "launcher:Docs"
assert apps.saved_name(rows, "recorded", "remove", known={"recorded"}) == "recorded"
"""
        self.py(code)

    def test_a_resolved_provider_never_fuzzy_matches_an_alias_or_shortcut(self):
        self.shortcut("Sketch-Bin", "omarchy-launch-webapp https://sketch.example/", "web-browser")
        self.assertEqual(self.remember("sketch", "install"), "sketch-bin")
        self.assertEqual(
            self.cli("--dry-run", "apps", "install", "sketch"), ["omarchy", "pkg", "add", "sketch-bin"]
        )
        code = """
import apps
apps.enriched_catalog = lambda: {
    "dingtalk-bin": dict(key="dingtalk-bin", display_name="DingTalk", category_path=["service"],
        search_aliases=["dingtalk-bin", "dingtalk"], route=["service", "dingtalk"],
        installer_kind="omarchy", eligible=False, note=""),
}
apps.defaults = lambda: set()
apps.run = lambda *a, **kw: ""
apps.pacman_sync_lookup = lambda key: ("found", f"Name : {key}") if key in ("code", "dingtalk-bin") else ("not_found", "")
apps.sync_db_findings = lambda: []
apps._only_provider = lambda key: {"runtime": "code", "dingtalk": "dingtalk-bin"}.get(key, "")
alias_row = dict(name="t3code-bin", display_name="T3 Code", search_aliases=["t3code-bin", "code"],
    route=["ai", "t3", "code"], installer_kind="omarchy", installed=False)
found = apps.find_app([alias_row], "runtime")
assert found["name"] == "code", found
assert apps.saved_name([alias_row], "runtime", "install") == "code"
# An ineligible catalog provider must stay blocked when resolved through a virtual name.
gated = apps.find_app([], "dingtalk")
assert gated["name"] == "dingtalk-bin" and not gated["eligible"], gated
try:
    apps.command(gated, "install")
except ValueError as exc:
    assert "not available" in str(exc), exc
else:
    raise AssertionError("bypassed region/eligibility gate for resolved provider")
"""
        self.py(code)

    def test_removing_a_dependency_package_and_pinning_a_repo_package(self):
        code = """
import apps
apps.enriched_catalog = lambda: {}
apps.defaults = lambda: set()
installed = {"dep-pkg": "dep-pkg", "awk": "gawk", "glibc": "glibc", "yay": "yay-bin"}
apps.run = lambda *a, **kw: installed.get(a[-1], "") if a[:2] == ("pacman", "-Qq") else ""
repo = {"python", "dep-pkg", "gawk", "quill", "omarchy-emacs", "emacs"}
apps.pacman_sync_lookup = lambda key: ("found", f"Name : {key}") if key in repo else ("not_found", "")
apps.sync_db_findings = lambda: []
dep = apps.find_app([], "dep-pkg")
assert dep["installed"] and dep["package"] and not dep["protected"], dep
assert apps.command(dep, "remove") == ["sudo", "pacman", "-R", "--", "dep-pkg"]
virt = apps.find_app([], "awk")
assert virt["name"] == "gawk" and virt["package"], virt
assert apps.command(virt, "remove") == ["sudo", "pacman", "-R", "--", "gawk"]
for protected_name in ("glibc", "yay"):
    prot = apps.find_app([], protected_name)
    assert prot["protected"], (protected_name, prot)
    try:
        apps.command(prot, "remove")
    except ValueError as exc:
        assert "manually" in str(exc), exc
    else:
        raise AssertionError(f"allowed removing protected dependency {protected_name}")
dev = dict(name="dev-python", display_name="Python", search_aliases=["dev-python", "python"],
    route=["dev-env", "python"], installer_kind="omarchy", installed=False)
aur_display = dict(name="quill-bin", display_name="Quill", search_aliases=["quill-bin", "quill"],
    route=[], installer_kind="aur", installed=True)
omarchy_emacs = dict(name="omarchy-emacs", display_name="Emacs", search_aliases=["omarchy-emacs", "emacs"],
    route=["editor", "emacs"], installer_kind="omarchy", installed=False)
assert apps.saved_name([dev], "python", "install") == "dev-python"
assert apps.saved_name([dev], "python", "packages") == "python"
assert apps.saved_name([aur_display], "quill", "packages") == "quill"
assert apps.saved_name([omarchy_emacs], "emacs", "packages") == "omarchy-emacs"
"""
        self.py(code)
        # Providers of any protected name stay protected regardless of default, explicit, or saved state.
        for virt, provider in (("yay", "yay-bin"), ("git", "git-alt")):
            for is_default in (False, True):
                for is_explicit in (False, True):
                    for saved_group in (None, "install", "ignore", "remove", "aur"):
                        self.config.write_text(
                            f'version = 1\n[apps]\n{saved_group} = ["{virt}"]\n'
                            if saved_group
                            else "version = 1\n"
                        )
                        self.fake_pacman(
                            installed={virt: provider, provider: provider, "ember": "ember"},
                            defaults=[virt] if is_default else [],
                            explicit=[provider, "ember"] if is_explicit else ["ember"],
                        )
                        for target in (virt, provider):
                            failure = self.cli("--dry-run", "apps", "remove", target, fail=True)[
                                "failure"
                            ]
                            self.assertIn(
                                "manually", failure, (virt, is_default, is_explicit, saved_group)
                            )
        self.config.write_text("version = 1\n")
        self.assertEqual(
            self.cli("--dry-run", "apps", "remove", "ember"), ["sudo", "pacman", "-R", "--", "ember"]
        )

    def test_a_protected_package_cannot_be_saved_for_removal(self):
        self.fake_pacman(
            installed={"git": "git", "yay": "yay-bin", "yay-bin": "yay-bin", "ember": "ember"},
            repository={"linux": "linux"},
        )
        # The last name is protected even where it is not installed.
        for typed, real in (("git", "git"), ("yay", "yay-bin"), ("yay-bin", "yay-bin"), ("linux",) * 2):
            failure = self.remember(typed, "remove", fail=True)
            self.assertEqual(failure, f"{real} is a protected package, so Omasync never removes it.")
        # A recorded AUR package is saved without a lookup, but it is still protected.
        self.write(".local/state/omasync/aur.json", '["yay-bin", "ember"]')
        self.assertIn("protected package", self.remember("yay-bin", "remove", fail=True))
        self.assertEqual(self.remember("ember", "remove"), "ember")
        for action in ("install", "ignore", "forget"):
            self.assertEqual(self.remember("git", action), "git")
        self.assertEqual(self.saved("remove"), ["ember"])
        # So is one that the settings file pins to the AUR.
        self.write(".local/state/omasync/aur.json", "[]")
        self.config.write_text('version = 1\n[apps]\naur = ["yay-bin"]\n')
        self.assertIn("protected package", self.remember("yay-bin", "remove", fail=True))
        # Omasync's own plugin is protected too, but it is not a package.
        manifest = '{"id": "braydonw.omasync", "name": "Omasync", "version": "1.0.0"}'
        plugin = self.write(".config/omarchy/plugins/braydonw.omasync/manifest.json", manifest).parent
        self.cmd("git", "init", "-q", str(plugin))
        self.cmd(
            *("git", "-C", str(plugin), "remote", "add", "origin"),
            "https://github.com/braydonw/omasync",
        )
        self.config.write_text(
            'version = 1\n[plugins]\ninstall = ["https://github.com/braydonw/omasync"]\n'
        )
        self.assertEqual(self.remember("Omasync", "remove", fail=True), "Unknown preference")

    def test_a_protected_package_named_like_another_app_keeps_both_rules(self):
        self.fake_pacman(installed={"hex": "hex", "yay": "hex"}, repository={"hex-bin": "hex-bin"})
        for recorded in ("[]", '["hex"]'):
            self.write(".local/state/omasync/aur.json", recorded)
            self.config.write_text('[apps]\ninstall = ["hex-bin"]\n')
            self.assertIn("hex is a protected package", self.remember("hex", "remove", fail=True))
            self.assertIn("omasync apps remember hex aur", self.remember("hex", "install", fail=True))
            self.assertIn("reads hex as hex-bin", self.remember("hex", "ignore", fail=True))
            self.assertIn("Nothing is saved for the hex", self.remember("hex", "forget", fail=True))
            self.assertEqual(self.saved("install"), ["hex-bin"])

    def test_the_plan_explains_a_saved_removal_of_a_protected_package(self):
        self.fake_pacman(
            installed={"git": "git", "yay": "yay-bin", "yay-bin": "yay-bin", "ember": "ember"},
            defaults=["yay"],
        )
        local = self.write(".config/omasync/local.toml", '[apps]\nremove = ["yay"]\n')
        self.config.write_text('version = 1\n[apps]\nremove = ["git", "linux"]\n')
        plan = self.cli("plan")
        # A protected package that is not installed already matches the choice.
        self.assertEqual(
            [(r["kind"], r["name"]) for r in plan], [("package-protected", r) for r in ("git", "yay")]
        )
        self.assertTrue(all(r["advisory"] for r in plan))
        text = self.cmd(CLI, "plan")
        self.assertIn("Omasync never removes it", text)
        self.assertNotIn("omasync apply", text)
        self.assertEqual(self.cli("--yes", "apply")["applied"], 0)
        # Each row names the command that clears it.
        for row, scope in zip(plan, ("shared", "local")):
            command = f"omasync apps remember {row['name']} forget {scope}"
            self.assertIn(command, row["value"])
            self.cli(*command.split()[1:])
        self.assertEqual(self.cli("plan"), [])
        self.assertNotIn("yay", local.read_text())
        # A choice in a profile that is not active names that profile.
        desk = self.write(".config/omasync/profiles/desk.toml", '[apps]\nremove = ["git"]\n')
        (row,) = self.cli("plan", "desk")
        self.assertIn("omasync apps remember git forget desk", row["value"])
        self.cli("apps", "remember", "git", "forget", "desk")
        self.assertNotIn("git", desk.read_text())
        self.config.write_text('version = 1\n[apps]\nremove = ["ember", "yay-bin"]\n')
        self.assertEqual(
            [(r["kind"], r["name"]) for r in self.cli("plan")],
            [("package-protected", "yay-bin"), ("remove", "ember")],
        )
        self.assertIn("omasync apply", self.cmd(CLI, "plan"))

    def test_launcher_previews_agree_with_real_command(self):
        omarchy = Path(self.env["OMARCHY_PATH"])
        (omarchy / "default/regions/us").mkdir(parents=True, exist_ok=True)
        (omarchy / "default/regions/us/applications").write_text("Maps\nFoo&Bar\n")
        (omarchy / "applications").mkdir(parents=True, exist_ok=True)
        for title in ("Maps", "Foo&Bar"):
            (omarchy / "applications" / f"{title}.desktop").write_text(
                SHORTCUT.format(title, "omarchy-launch-webapp https://sample.example/", "web-browser")
            )
        failure = self.remember("launcher:Maps", "install", "--expect-review", "abc", fail=True)
        self.assertIn("only to a custom launcher", failure)
        self.assertEqual(self.remember("launcher:Foo&Bar", "install"), "Foo&Bar")
        self.shortcut("Notes", "omarchy-launch-webapp https://notes.example/", "web-browser")
        stale = self.remember("launcher:Notes", "install", "--expect-review", "stale", fail=True)
        self.assertIn("changed after the review", stale)
        self.assertEqual(self.remember("launcher:Notes", "install"), "Notes")
        stale_forget = self.remember("launcher:Notes", "forget", "--expect-review", "stale", fail=True)
        self.assertIn("changed after the review", stale_forget)

    def test_extra_previews_refuse_a_review_token_like_the_real_command(self):
        for dry in ((), ("--dry-run",)):
            args = ("apps", "remember", "plugin:https://github.com/example/clock", "install")
            failure = self.cli(*dry, *args, "--expect-review", "abc", fail=True)["failure"]
            self.assertIn("only to a custom launcher", failure)

    def test_install_and_remove_resolve_provided_names(self):
        for typed, real in (("sketch", "sketch-bin"), ("mica", "mica")):
            result = self.cli("--dry-run", "apps", "install", typed)
            self.assertEqual(result, ["omarchy", "pkg", "add", real])
        result = self.cli("--dry-run", "apps", "remove", "quill")
        self.assertEqual(result, ["sudo", "pacman", "-R", "--", "quill-editor"])
        self.assertEqual(
            self.cli("--dry-run", "apps", "install", "nowhere"), ["yay", "-Sa", "--", "nowhere"]
        )

    def test_a_package_name_is_kept_when_another_package_provides_it(self):
        self.fake_pacman(
            installed={"node": "node-lts", "node-lts": "node-lts"},
            repository={"node": "node", "node-lts": "node-lts"},
            defaults=["node"],
        )
        for action in ("install", "remove", "ignore"):
            self.assertEqual(self.remember("node", action), "node")
        self.assertEqual(self.remember("node-lts", "install"), "node-lts")

    def test_a_saved_provider_marks_the_default_it_provides(self):
        self.fake_pacman(
            repository={"sketch": "sketch-bin", "sketch-bin": "sketch-bin"}, defaults=["sketch"]
        )
        self.assertEqual(self.remember("sketch", "install"), "sketch-bin")
        rows = [r for r in self.cli("apps") if "sketch" in r["name"]]
        self.assertEqual([(r["name"], r["desired"]) for r in rows], [("sketch-bin", "install")])

    def test_a_missing_database_never_counts_as_a_clean_miss(self):
        self.py("""
import apps
from common import RunResult
apps.run = lambda *a, **kw: RunResult(1, b"", b"error: target not found: sketch")
apps.sync_db_findings = lambda: []
assert apps.repository_provider("sketch") == ""
apps.sync_db_findings = lambda: ["extra.db is missing"]
try:
    apps.repository_provider("sketch")
except ValueError as exc:
    assert "omarchy-update" in str(exc), exc
else:
    raise AssertionError("treated a missing database as a clean miss")
""")

    def test_a_provided_name_is_classified_as_its_package(self):
        self.py("""
import app_catalog, apps
assert app_catalog.classify_package("nvim", provider="neovim")[0] == ["editor"]
assert app_catalog.classify_package("my-lib", provider="libfoo")[0] == ["system", "libraries"]
assert app_catalog.classify_package("jack", provider="pipewire-jack")[0] == ["system", "core"]
assert apps.package_type("neovim", "") == "tui"
""")

    def test_ambiguous_names_are_refused(self):
        self.shortcut("Demo", "omarchy-launch-webapp https://demo.example/")
        self.shortcut("DEMO", "omarchy-launch-webapp https://other.example/")
        failure = self.remember("demo", "install", fail=True)
        self.assertIn("matches more than one item", failure)
        self.assertIn("launcher:DEMO, launcher:Demo", failure)

    def test_refusals_do_not_repeat_a_private_url(self):
        for action in ("install", "aur", "packages", "forget", "skip"):
            failure = self.remember("https://user:hidden@sample.invalid/x", action, fail=True)
            self.assertNotIn("hidden", failure)
            self.assertNotIn("sample.invalid", failure)

    def test_a_package_wins_over_a_shortcut_omasync_cannot_manage(self):
        self.shortcut("Mica", "mica --open")
        self.assertEqual(self.remember("Mica", "install", fail=True)[:13], "Omasync found")
        self.assertEqual(self.remember("mica", "install"), "mica")
        code = """
import apps, configuration as c
rows = apps.inventory(c.config())
assert any(r["name"] == "launcher:Mica" for r in rows)
assert apps.lookup(rows, "mica")["name"] == "mica"
assert apps.lookup(rows, "launcher:Mica")["name"] == "launcher:Mica"
"""
        self.py(code)

    def test_unmanaged_lists_only_launchers_omasync_can_manage(self):
        self.shortcut("Docs", "omarchy-launch-webapp https://docs.example/", "web-browser")
        self.shortcut("Mica", "mica --open")
        rows = self.cli("apps", "unmanaged")
        launchers = [row["name"] for row in rows if row["name"].startswith("launcher:")]
        self.assertEqual(launchers, ["launcher:Docs"])

    def test_plan_says_how_to_apply_only_when_something_is_pending(self):
        self.assertEqual(self.cmd(CLI, "plan").strip(), "Nothing to apply.")
        self.assertEqual(self.cli("plan"), [])
        self.config.write_text('version = 1\n[apps]\ninstall = ["mica"]\n')
        self.write(".config/omasync/profiles/desk.toml", '[apps]\ninstall = ["sketch-bin"]\n')
        text = self.cmd(CLI, "plan")
        self.assertIn("mica", text)
        self.assertTrue(
            text.rstrip().endswith("Run omasync apply to review and make these changes."), text
        )
        self.assertIn("Run omasync profile use desk to", self.cmd(CLI, "plan", "desk"))
        self.assertNotIn("omasync apply", json.dumps(self.cli("plan")))

    def test_an_advisory_only_plan_does_not_ask_for_apply(self):
        self.py(f"""
import importlib.machinery, importlib.util
loader = importlib.machinery.SourceFileLoader("cli_mod", {str(CLI)!r})
mod = importlib.util.module_from_spec(importlib.util.spec_from_loader("cli_mod", loader))
loader.exec_module(mod)
assert mod._plan_note([{{"kind": "info", "advisory": True}}, {{"kind": "plugin-drift"}}], []) == ""
assert "omasync apply" in mod._plan_note([{{"kind": "info", "advisory": True}}, {{"kind": "install"}}], [])
""")

    def test_the_plan_explains_a_saved_removal_that_omasync_cannot_uninstall(self):
        self.fake_pacman(
            installed={
                k: k
                for k in (
                    "ember",
                    "git",
                    "mangohud",
                    "gamescope",
                    "gamemode",
                    "lib32-mangohud",
                    "lib32-gamemode",
                    "t3code-nightly-bin",
                )
            }
        )
        commands = json.dumps(
            {
                "commands": [
                    {"group": "install", "hidden": False, "name": "dev-env", "args": "<node|ruby>"},
                    {"group": "install", "hidden": False, "name": "gaming tools", "args": ""},
                    {"group": "install", "hidden": False, "name": "gaming battlenet", "args": ""},
                    {"group": "install", "hidden": False, "name": "ai t3 code", "args": ""},
                ]
            }
        )
        omarchy = self.base / "fake-pacman/omarchy"
        omarchy.write_text(
            f"#!/bin/sh\ncase \"$1\" in\nregion) echo us ;;\ncommands) printf '%s\\n' '{commands}' ;;\nesac\n"
        )
        omarchy.chmod(0o755)
        mise = self.base / "fake-pacman/mise"
        mise.write_text("#!/bin/sh\necho bitwarden\n")
        mise.chmod(0o755)
        self.write(".config/mise/conf.d/omasync-bitwarden.toml", '[tools]\nbitwarden = "latest"\n')
        mise_node = self.home / ".local/share/mise/installs/node/22.0.0"
        mise_node.mkdir(parents=True)
        for name in ("bitwarden-cli", "dev-node", "gaming-tools", "t3code-bin", "battlenet"):
            self.assertEqual(self.remember(name, "remove"), name)
        # battlenet is not installed here, so only installed unremovable apps appear.
        plan = self.cli("plan")
        self.assertEqual(
            [(r["kind"], r["name"]) for r in plan],
            [
                ("remove-manual", "bitwarden-cli"),
                ("remove-manual", "dev-node"),
                ("remove-manual", "gaming-tools"),
                ("remove-manual", "t3code-bin"),
            ],
        )
        self.assertTrue(all(r.get("advisory") is True for r in plan))
        self.assertTrue(all("uninstaller" in r["value"] for r in plan))
        text = self.cmd(CLI, "plan")
        for needle in (
            "remove-manual",
            "bitwarden-cli",
            "dev-node",
            "gaming-tools",
            "t3code-bin",
            "uninstaller",
        ):
            self.assertIn(needle, text)
        self.assertNotIn("omasync apply", text)
        # Advisory rows are never run or counted as applied.
        self.assertEqual(self.cli("--yes", "apply")["applied"], 0)
        apply_text = self.cmd(CLI, "--yes", "apply")
        for name in ("bitwarden-cli", "dev-node", "gaming-tools", "t3code-bin"):
            self.assertIn(f"advisory {name}", apply_text)
        # Protected packages get their own row, and unrecognized launchers stay omitted.
        self.shortcut("Mica", "mica --open")
        self.config.write_text(
            'version = 1\n[apps]\nremove = ["dev-node", "git", "ember"]\n'
            '[launchers.omarchy]\nremove = ["Mica"]\n'
        )
        self.assertEqual(
            [(r["kind"], r["name"]) for r in self.cli("plan")],
            [("remove-manual", "dev-node"), ("package-protected", "git"), ("remove", "ember")],
        )
        self.assertIn("omasync apply", self.cmd(CLI, "plan"))
        # A profile choice shows up when previewing that profile, and clears once uninstalled.
        self.config.write_text("version = 1\n")
        self.write(".config/omasync/profiles/desk.toml", '[apps]\nremove = ["dev-node"]\n')
        self.assertEqual(
            [(r["kind"], r["name"]) for r in self.cli("plan", "desk")],
            [("remove-manual", "dev-node")],
        )
        mise_node.rmdir()
        self.assertEqual(self.cli("plan", "desk"), [])

    def test_completion_offers_timer_and_its_actions(self):
        for words, expected in (
            ("omasync tim", ["timer"]),
            ("omasync timer ", ["status", "enable", "disable"]),
            ("omasync defaults save ", ["agent", "browser", "dictation", "editor", "terminal", "all"]),
        ):
            parts = words.split(" ")
            script = (
                f"source {ROOT / 'shell.bash'}; COMP_WORDS=({' '.join(p or chr(39) * 2 for p in parts)}); "
                f"COMP_CWORD={len(parts) - 1}; _omasync_complete; printf '%s\\n' \"${{COMPREPLY[@]}}\""
            )
            out = subprocess.run(
                ["bash", "-c", script], capture_output=True, text=True, check=True
            ).stdout
            self.assertEqual(out.split(), expected)


if __name__ == "__main__":
    unittest.main()
