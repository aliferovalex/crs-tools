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
from crs_tools.repository.repository_connection import AuthenticationError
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
        def selection(expected):
            with mock.patch.object(Path, "read_bytes", return_value=json.dumps(components).encode()):
                self.assertEqual(doctor.targets(full, config, [], "workspace", "components.json"),
                                 (expected, ["test"]))

        selection(["extra-test", profile])
        full["environments"]["test"]["extensions"] = {}
        del full["repositories"]["extra-test"], full["runtime"]["designer"]
        components["test"] = []
        setup.profiles(config, json.dumps(full).encode(), None, profile)
        selection([profile])

    def test_first_run_commands(self):
        # Only pass tokens to known parsers. Never run shell commands from the guide.
        commands = [shlex.split(line) for block in examples("../INSTALL.md", "powershell")
                    for line in block.splitlines() if line.strip()]
        self.assertEqual(commands.pop(0), ["python", "--version"])
        for command in commands:
            self.assertEqual(command[:2], ["python", "tools/crs.py"])
        initial, session, native, search, read, register, xml, source, check, start = [
            command[2:] for command in commands]
        root = "C:/work/sample/"
        path = root + "crs.config.json"
        components = root + "components.json"
        self.assertEqual(session[:2], ["auth", "session"])
        with mock.patch.object(auth, "shared") as shared, mock.patch.object(sys, "stdin", io.StringIO()), \
                mock.patch.object(sys, "stdout", io.StringIO()):
            self.assertEqual(auth.main(session[2:]), 0)
            shared.assert_called_once_with(path)
        for args, mode, profiles, offline, selection in (
                (initial, "native", [], True, None), (native, "native", ["main-test"], False, None),
                (xml, "xml", ["main-test"], True, None), (check, "workspace", [], False, components)):
            self.assertEqual(args[0], "doctor")
            self.assertIn("--json", args)
            with mock.patch.object(doctor, "diagnose", return_value={"ok": True}) as diagnose, \
                    mock.patch.object(sys, "stdout", io.StringIO()):
                self.assertEqual(doctor.main(args[1:]), 0)
                diagnose.assert_called_once_with(path, mode=mode, profiles=profiles, components=selection,
                                                 offline=offline, minimum_free=0)
        minimal, find, fetch, *_ = json_examples("../INSTALL.md")
        for args, filename, request in ((search, "search.json", find), (read, "read.json", fetch)):
            files = {Path(root + filename).resolve(): request, Path(path).resolve(): minimal}
            with mock.patch.object(Path, "read_bytes", autospec=True,
                                   side_effect=lambda p: json.dumps(files[p.resolve()]).encode()), \
                    mock.patch.object(cli, "run_configured", return_value={}) as run, \
                    mock.patch.object(sys, "stdin", io.TextIOWrapper(io.BytesIO())), \
                    mock.patch.object(sys, "stdout", io.TextIOWrapper(io.BytesIO())):
                self.assertEqual(cli.main(args), 0)
                self.assertEqual(run.call_args.args[0], cli.validate(request))
        for args, src in ((register, None), (source, root + "profiles.json")):
            self.assertEqual(args[0], "setup")
            call = self.parse_setup(args[1:])
            self.assertEqual(call.args, (path, "$HOME/.codex/config.toml", "codex", "main-test"))
            self.assertEqual(call.kwargs["source"], src)
            self.assertFalse(call.kwargs["offline"])
        self.assertEqual(start[:2], ["workspace", "bootstrap"])
        with mock.patch.object(bootstrap, "bootstrap", return_value={"ok": True}) as prepare, \
                mock.patch.object(Path, "read_bytes", autospec=True, return_value=b'{"test":["Extra"]}') as load, \
                mock.patch.object(sys, "stdout", io.StringIO()):
            self.assertEqual(bootstrap.main(start[2:]), 0)
            load.assert_called_once_with(Path(components))
            prepare.assert_called_once_with(path, {"test": ["Extra"]}, allow_partial=False)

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
