"""Check public documentation without credentials or repository calls."""
import io
import json
import os
from pathlib import Path
import re
import shlex
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

from crs_tools.agent import auth, cli, mcp
from crs_tools.onboarding import bootstrap, doctor, setup
from crs_tools.repository.repository_connection import AuthenticationError, repository_alias
from crs_tools.runtime import resource_limits

ROOT = Path(__file__).resolve().parents[1]
REFERENCE = ROOT / "docs" / "cli.md"


def examples(name, language):
    body = (ROOT / "docs" / name).read_text(encoding="utf-8")
    return re.findall(r"^```" + language + r"[ \t]*\n(.*?)\n```[ \t]*$", body, re.M | re.S)


def json_examples(name):
    return [cli.load_json(block.encode("utf-8")) for block in examples(name, "json")]


class ReferenceTests(unittest.TestCase):
    def test_up_to_date(self):
        subprocess.run([sys.executable, "-B", str(ROOT / "tools/build_cli_reference.py"), "--check"],
                       cwd=ROOT, check=True)

    def test_public_actions_and_schemas(self):
        content = REFERENCE.read_text(encoding="utf-8")
        sections = {s.splitlines()[0]: s for s in content.split("\n## ")[1:] if s.splitlines()[0] in cli.ACTIONS}
        self.assertEqual(set(sections), set(cli.ACTIONS))
        public = mcp.tool_definitions()
        for name, tool in mcp.tool_definitions(True, True).items():
            action = mcp.TOOL_ACTIONS[name]
            with self.subTest(action=action):
                section = sections[action]
                self.assertIn(f"`{name}`", section)
                blocks = [json.loads(b) for b in re.findall(r"```json\n(.*?)\n```", section, re.S)]
                self.assertEqual(blocks.pop(), tool["inputSchema"])
                self.assertEqual(len(blocks), int(name in public))
                if blocks:
                    self.assertEqual(blocks[0]["action"], action)
                    self.check_example(blocks[0])

    def test_workflow_examples(self):
        public = mcp.tool_definitions()
        for guide in ("workflows.md", "preparation.md", "administration.md", "mcp-install.md"):
            blocks = json_examples(guide)
            if guide == "mcp-install.md":
                # The profile, empty-password file and client registration are checked separately.
                blocks = [block for block in blocks if "name" in block]
            self.assertTrue(blocks, guide)
            for index, request in enumerate(blocks):
                with self.subTest(guide=guide, example=index):
                    if "name" in request:
                        self.assertEqual(set(request), {"name", "arguments"})
                        schema = public[request["name"]]["inputSchema"]
                        args = request["arguments"]
                        self.assertTrue(set(schema["required"]) <= args.keys() <= schema["properties"].keys())
                        request = dict(schema=1, action=mcp.TOOL_ACTIONS[request["name"]],
                                       profile=args.pop("profile"), params=args)
                    self.assertNotIn(request["action"], mcp.WRITE_ACTIONS)
                    self.check_example(request)

    def test_guide_tools_and_permissions(self):
        catalog = mcp.tool_definitions(True, True)
        for guide in ("mcp-install.md", "preparation.md", "administration.md"):
            body = (ROOT / "docs" / guide).read_text(encoding="utf-8")
            names = set(re.findall(r"`(crs_\w+)`", body))
            self.assertLessEqual(names, catalog.keys(), guide)
        install = (ROOT / "docs/mcp-install.md").read_text(encoding="utf-8")
        rows = re.findall(r"^\| `(--allow-[\w-]+)` \| (.+?) \|$", install, re.M)
        public = mcp.tool_definitions().keys()
        expected = {
            "--allow-user-writes": mcp.tool_definitions(True, False).keys() - public,
            "--allow-configuration-writes": mcp.tool_definitions(False, True).keys() - public,
        }
        self.assertEqual(len(rows), len(expected))
        self.assertEqual({flag: set(re.findall(r"`(crs_\w+)`", row)) for flag, row in rows}, expected)

    def test_installation_examples(self):
        profile, secrets, client = [block for block in json_examples("mcp-install.md") if "name" not in block]
        self.assertEqual(profile["repositories"]["local"]["authentication"], "interactive")
        setup.profiles(ROOT / "crs.config.json", json.dumps(profile).encode(), None, "local")
        self.assertEqual(secrets, {"CRS_REPOSITORY_PASSWORD": ""})
        loader, = examples("mcp-install.md", "python")
        compile(loader, "mcp-install.md", "exec")
        server = self.example_server()
        self.assertEqual(client, {"mcpServers": {"crs-tools": server}})
        raw = json.dumps(client).encode()
        self.assertEqual(setup.registration("json", raw, {"crs-tools": server}), raw)

    @unittest.skipIf(sys.version_info < (3, 11), "Codex registration needs the standard TOML parser")
    def test_codex_registration_example(self):
        raw, = examples("mcp-install.md", "toml")
        server = dict(self.example_server(), env_vars=[], startup_timeout_sec=30,
                      tool_timeout_sec=mcp.DEFAULT_TIMEOUT + 60)
        self.assertEqual(setup.registration("codex", raw.encode(), {"crs-tools": server}), raw.encode())

    def parse_setup(self, args):
        # Parse only the setup arguments. Never publish client settings.
        with mock.patch.object(setup, "setup", return_value={"ok": True}) as install, \
                mock.patch.object(sys, "stdout", io.StringIO()):
            self.assertEqual(setup.main(args), 0)
        return install.call_args

    def test_first_run_examples(self):
        minimal, search, read, compiler, full, components = json_examples("../INSTALL.md")
        profile = "main-test"
        config = ROOT / "crs.config.json"
        self.assertEqual(set(minimal), {"schema", "repositories"})
        self.assertEqual(set(minimal["repositories"]), {profile})
        self.assertEqual(minimal["repositories"][profile]["authentication"], "interactive")
        self.assertEqual(set(compiler), {"runtime"})
        self.assertEqual(compiler["runtime"], {"ibcmd": full["runtime"]["ibcmd"]})
        self.assertTrue(full["runtime"]["designer"])
        self.assertEqual(components, {"test": ["Extra"]})
        for document in (minimal, {**minimal, **compiler}, full):
            setup.profiles(config, json.dumps(document).encode(), None, profile)
        self.assertEqual((search["action"], read["action"]), ("objects.search", "objects.read"))
        self.assertEqual(read["params"]["format"], "native")
        for request in (search, read):
            self.assertEqual(request["profile"], profile)
            normalized = cli.validate(request)
            cli.configuration(config, profile, normalized["action"], normalized["params"], document=minimal)
        cli.validate(dict(read, params=dict(read["params"], format="xml")))

        # Check both the documented selection and its configuration-only variant.
        self.assertEqual(self.selected_profiles(full, components), (["extra-test", profile], ["test"]))
        full["environments"]["test"]["extensions"] = {}
        del full["repositories"]["extra-test"], full["runtime"]["designer"]
        components["test"] = []
        setup.profiles(config, json.dumps(full).encode(), None, profile)
        self.assertEqual(self.selected_profiles(full, components), ([profile], ["test"]))

    def selected_profiles(self, document, selection):
        with mock.patch.object(Path, "read_bytes", return_value=json.dumps(selection).encode()):
            return doctor.targets(document, ROOT / "crs.config.json", [], "workspace", "components.json")

    def command_examples(self, guide):
        # Only pass tokens to known parsers. Never run shell commands from the guide.
        commands = [shlex.split(line) for block in examples(guide, "powershell")
                    for line in block.splitlines() if line.strip()]
        if guide == "../INSTALL.md":
            self.assertEqual(commands.pop(0), ["python", "--version"])
        for command in commands:
            self.assertEqual(command[:2], ["python", "tools/crs.py"])
        return [command[2:] for command in commands]

    def check_session(self, session, path):
        self.assertEqual(session[:2], ["auth", "session"])
        with mock.patch.object(auth, "shared") as shared, mock.patch.object(sys, "stdin", io.StringIO()), \
                mock.patch.object(sys, "stdout", io.StringIO()):
            self.assertEqual(auth.main(session[2:]), 0)
            shared.assert_called_once_with(path)

    def check_doctor(self, args, path, mode, profiles, offline, selection):
        self.assertEqual(args[0], "doctor")
        self.assertIn("--json", args)
        with mock.patch.object(doctor, "diagnose", return_value={"ok": True}) as diagnose, \
                mock.patch.object(sys, "stdout", io.StringIO()):
            self.assertEqual(doctor.main(args[1:]), 0)
            diagnose.assert_called_once_with(path, mode=mode, profiles=profiles, components=selection,
                                             offline=offline, minimum_free=0)

    def check_request(self, args, path, document, filename, request):
        files = {Path(filename).resolve(): request, Path(path).resolve(): document}
        with mock.patch.object(Path, "read_bytes", autospec=True,
                               side_effect=lambda p: json.dumps(files[p.resolve()]).encode()), \
                mock.patch.object(cli, "run_configured", return_value={}) as run, \
                mock.patch.object(sys, "stdin", io.TextIOWrapper(io.BytesIO())), \
                mock.patch.object(sys, "stdout", io.TextIOWrapper(io.BytesIO())):
            self.assertEqual(cli.main(args), 0)
            self.assertEqual(run.call_args.args[0], cli.validate(request))

    def check_bootstrap(self, start, path, components, selection):
        self.assertEqual(start[:2], ["workspace", "bootstrap"])
        with mock.patch.object(bootstrap, "bootstrap", return_value={"ok": True}) as prepare, \
                mock.patch.object(Path, "read_bytes", autospec=True, return_value=json.dumps(selection).encode()) as load, \
                mock.patch.object(sys, "stdout", io.StringIO()):
            self.assertEqual(bootstrap.main(start[2:]), 0)
            load.assert_called_once_with(Path(components))
            prepare.assert_called_once_with(path, selection, allow_partial=False)

    def test_first_run_commands(self):
        initial, session, native, search, read, register, xml, source, check, start = self.command_examples(
            "../INSTALL.md")
        root = "C:/work/sample/"
        path = root + "crs.config.json"
        components = root + "components.json"
        self.check_session(session, path)
        self.check_doctor(initial, path, "native", [], True, None)
        self.check_doctor(native, path, "native", ["main-test"], False, None)
        self.check_doctor(xml, path, "xml", ["main-test"], True, None)
        self.check_doctor(check, path, "workspace", [], False, components)
        minimal, find, fetch, _, _, selection = json_examples("../INSTALL.md")
        self.check_request(search, path, minimal, root + "search.json", find)
        self.check_request(read, path, minimal, root + "read.json", fetch)
        for args, src in ((register, None), (source, root + "profiles.json")):
            self.assertEqual(args[0], "setup")
            call = self.parse_setup(args[1:])
            self.assertEqual(call.args, (path, "$HOME/.codex/config.toml", "codex", "main-test"))
            self.assertEqual(call.kwargs["source"], src)
            self.assertFalse(call.kwargs["offline"])
        self.check_bootstrap(start, path, components, selection)

    def test_onboarding_registry(self):
        document, selection, https, fallback, status, storage = json_examples("../ONBOARDING.md")
        config = ROOT / "crs.config.json"
        profiles = document["repositories"]
        environments = document["environments"]
        setup.profiles(config, json.dumps(document).encode(), None, "main-dev")
        self.assertEqual(set(environments), {"dev", "test", "release"})
        self.assertEqual(len(profiles), 9)
        self.assertEqual(document["runtime"].keys(), {"ibcmd", "designer"})
        runtime = dict(document["runtime"], **fallback["runtime"])
        setup.profiles(config, json.dumps(dict(document, runtime=runtime)).encode(), None, "main-dev")
        self.assertEqual(set(runtime), {"ibcmd", "designer", "ibcmd_fallback"})
        self.assertEqual(Path(runtime["ibcmd_fallback"]).name, "ibcmd.exe")

        # Compare the source table independently of both JSON documents.
        body = (ROOT / "ONBOARDING.md").read_text(encoding="utf-8")
        def table(first_column):
            block = body[body.index("| " + first_column + " |"):].split("\n\n", 1)[0]
            return [[cell.strip() for cell in row.strip("|").split("|")] for row in block.splitlines()]

        header, _, *rows = table("Компонент")
        names = [name.lower() for name in header[1:]]
        self.assertEqual(names, ["dev", "test", "release"])
        expected = {name: {} for name in names}
        for component, *addresses in rows:
            self.assertEqual(len(addresses), len(names))
            for name, address in zip(names, addresses):
                if address != "—":
                    self.assertNotIn(component, expected[name])
                    expected[name][component] = "tcp://example.org:1542" + address
        mapping = table("Имя среды")[2:]
        self.assertEqual([row[0] for row in mapping], names)
        for name, primary, branch, extensions in mapping:
            env = environments[name]
            self.assertEqual(primary, env["configuration"])
            self.assertEqual(branch, "storage/" + name)
            self.assertCountEqual(extensions.split(", "), env["extensions"].values())
            main = profiles[env["configuration"]]
            self.assertEqual(env["configuration"], "main-" + name)
            self.assertEqual(main["url"], expected[name].pop("Основная конфигурация"))
            self.assertEqual({key: profiles[value]["url"] for key, value in env["extensions"].items()},
                             expected[name])
            self.assertEqual(main["cache_directory"], name + "/cache")
            self.assertEqual(main["shared_native_directory"], "shared")
            self.assertEqual(env["git_directory"], "xml.git")
            self.assertEqual(env["source_directory"], name + "/src")
            self.assertEqual("rlm" in main, name == "dev")
        self.assertEqual(profiles["main-dev"]["rlm"]["directory"], "dev/src/cf")
        for name in ("dev", "release"):
            self.assertEqual(environments[name]["extensions"]["Hotfix"], "hotfix")
        self.assertEqual(self.selected_profiles(document, selection), (sorted(profiles), sorted(names)))

        self.assertEqual(https.keys(), {"url", "repository"})
        self.assertTrue(https["url"].startswith("https://"))
        self.assertEqual(repository_alias(https["url"], https["repository"]),
                         repository_alias(profiles["main-test"]["url"]))
        self.assertEqual(repository_alias(https["url"]), "maincr")
        self.assertEqual((status["action"], status["params"]), ("workspace.status", {"check_remote": False}))
        self.assertEqual((storage["action"], storage["params"]), ("workspace.storage", {"scope": "project"}))
        for request in (status, storage):
            self.assertEqual(request["profile"], "test")
            cli.validate(request)
        with self.assertRaises(ValueError):
            self.selected_profiles(document, dict(selection, release=["Exchange"]))
        environments["release"]["source_directory"] = "test/cache/src"
        with self.assertRaises(ValueError):
            self.selected_profiles(document, selection)

    def test_onboarding_commands(self):
        commands = self.command_examples("../ONBOARDING.md")
        initial, session, native, check, start, status, storage = commands
        root = "C:/work/Project/"
        path = root + "crs.config.json"
        components = root + "components.json"
        document, selection, _, _, local, disk = json_examples("../ONBOARDING.md")
        self.check_doctor(initial, path, "workspace", [], True, None)
        self.check_session(session, path)
        self.check_doctor(native, path, "native", ["main-test"], False, None)
        self.check_doctor(check, path, "workspace", [], False, components)
        self.check_bootstrap(start, path, components, selection)
        with mock.patch.object(cli, "require_git"):
            self.check_request(status, path, document, root + "status.json", local)
            self.check_request(storage, path, document, root + "storage.json", disk)

    def example_server(self):
        prefix = r".\tools\crs.cmd setup "
        command, = [block for block in examples("mcp-install.md", "powershell") if block.startswith(prefix)]
        install = self.parse_setup(shlex.split(command[len(prefix):]))
        config, client_config, client, profile = install.args
        self.assertEqual((client_config, client, profile), ("$HOME/.codex/config.toml", "codex", "local"))
        return dict(command="C:/Program Files/Python311/python.exe",
                    args=["C:/work/crs-tools/tools/crs_mcp.py", "--config", config,
                          "--workspace", install.kwargs["workspace"]])

    def test_interface_examples(self):
        request, call, success, failure, policy = json_examples("interfaces.md")
        self.assertEqual(request["action"], "connect")
        self.check_example(request)
        self.assertEqual(set(call), {"name", "arguments"})
        self.assertIn(call["name"], mcp.tool_definitions())
        action = mcp.TOOL_ACTIONS[call["name"]]
        self.assertEqual(action, request["action"])
        self.assertEqual(set(policy), {"limits"})
        self.assertTrue(resource_limits.validate(policy["limits"]))

        # Exercise the actual CLI envelopes and MCP conversion. Only the session is fake.
        config = ROOT / "examples" / "cli.config.json"
        for status, expected in enumerate((success, failure)):
            with self.subTest(status=status):
                stdin = io.TextIOWrapper(io.BytesIO(json.dumps(request).encode()))
                stdout = io.TextIOWrapper(io.BytesIO())
                with mock.patch("crs_tools.agent.auth.open_session") as open_session, \
                        mock.patch.dict(os.environ, {"CRS_REPOSITORY_PASSWORD": ""}), \
                        mock.patch.object(sys, "stdin", stdin), mock.patch.object(sys, "stdout", stdout):
                    if status:
                        open_session.side_effect = AuthenticationError
                    else:
                        open_session.return_value.version.return_value = "11111111-2222-4333-8444-555555555555"
                    code = cli.main(["--config", str(config)])
                response = cli.load_json(stdout.buffer.getvalue())
                self.assertEqual(response, expected)
                self.assertEqual(code, status)
                runner = mock.Mock(return_value=response)
                output = io.BytesIO()
                server = mcp.Server(runner, output)
                self.addCleanup(server.pool.shutdown)
                server.call(1, action, call["arguments"])
                runner.assert_called_once_with(request)
                result = cli.load_json(output.getvalue())["result"]
                self.assertEqual(result["structuredContent"], expected)
                self.assertEqual(json.loads(result["content"][0]["text"]), expected)
                self.assertIs(result["isError"], bool(status))

    def check_example(self, request):
        if not request["params"].keys() & {"source_file", "directory", "prepared_directory", "plan_file",
                                          "output_file", "output_directory"}:
            cli.validate(request)
            return
        with tempfile.TemporaryDirectory() as temp:
            params = request["params"]
            for key in ("output_directory", "source_file", "directory", "prepared_directory", "plan_file", "output_file"):
                if key in params:
                    params[key] = str(Path(temp) / Path(params[key]).name)
            for key in ("directory", "prepared_directory"):
                if key in params:
                    Path(params[key]).mkdir()
            if "source_file" in params:
                Path(params["source_file"]).touch()
            cli.validate(request)
