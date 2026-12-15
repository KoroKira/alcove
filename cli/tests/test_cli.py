"""Unit tests for the Alcove CLI. HTTP is faked; no network, no server."""

import io
import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from alcove_cli.client import AlcoveClient, AuthError, ConfigError, NotFoundError
from alcove_cli.main import derive_title, main
from alcove_cli.render import render_pad_markdown, render_workspace_markdown

TOKEN = "alcove_at_" + "x" * 24  # obviously fake, low entropy
ENV = {"ALCOVE_API_TOKEN": TOKEN, "ALCOVE_BASE_URL": "https://alcove.example/"}


class FakeTransport:
    """Records requests and replays queued (status, payload) responses."""

    def __init__(self, *responses):
        self.responses = list(responses)
        self.requests = []

    def __call__(self, method, url, headers, body):
        self.requests.append(
            {
                "method": method,
                "url": url,
                "headers": headers,
                "body": json.loads(body) if body else None,
            }
        )
        status, payload = self.responses.pop(0)
        raw = payload if isinstance(payload, bytes) else json.dumps(payload).encode()
        return status, {}, raw


def run(argv, transport, env=None, stdin=""):
    out, err = io.StringIO(), io.StringIO()
    code = main(
        argv,
        env=ENV if env is None else env,
        transport=transport,
        stdin=io.StringIO(stdin),
        stdout=out,
        stderr=err,
    )
    return code, out.getvalue(), err.getvalue()


PAD = {
    "id": "11111111-1111-1111-1111-111111111111",
    "owner_id": "u1",
    "display_name": "Notes",
    "pad_type": "document",
    "updated_at": "2026-12-15T01:00:00Z",
    "tags": ["cli"],
    "folder": None,
}


class ClientTests(unittest.TestCase):
    def test_bearer_header_and_base_url_normalised(self):
        transport = FakeTransport((200, []))
        AlcoveClient("https://alcove.example/", TOKEN, transport=transport).list_pads()
        request = transport.requests[0]
        self.assertEqual(request["url"], "https://alcove.example/api/v1/pads")
        self.assertEqual(request["headers"]["Authorization"], f"Bearer {TOKEN}")

    def test_missing_token_is_config_error(self):
        with self.assertRaises(ConfigError):
            AlcoveClient("https://alcove.example", "")

    def test_401_maps_to_auth_error_without_leaking_token(self):
        transport = FakeTransport(
            (401, {"detail": {"code": "unauthenticated", "message": f"bad {TOKEN}"}})
        )
        client = AlcoveClient("https://alcove.example", TOKEN, transport=transport)
        with self.assertRaises(AuthError) as caught:
            client.list_pads()
        self.assertEqual(caught.exception.exit_code, 3)
        self.assertNotIn(TOKEN, str(caught.exception))

    def test_insufficient_scope_names_the_scope(self):
        transport = FakeTransport(
            (
                403,
                {
                    "detail": {
                        "code": "insufficient_scope",
                        "message": "Scope 'search:read' is required",
                        "required_scope": "search:read",
                    }
                },
            )
        )
        client = AlcoveClient("https://alcove.example", TOKEN, transport=transport)
        with self.assertRaises(AuthError) as caught:
            client.search("x")
        self.assertIn("search:read", str(caught.exception))

    def test_404_maps_to_not_found(self):
        transport = FakeTransport(
            (404, {"detail": {"code": "not_found", "message": "Pad not found"}})
        )
        client = AlcoveClient("https://alcove.example", TOKEN, transport=transport)
        with self.assertRaises(NotFoundError) as caught:
            client.get_pad(PAD["id"])
        self.assertEqual(caught.exception.exit_code, 4)

    def test_search_query_is_url_encoded(self):
        transport = FakeTransport((200, []))
        AlcoveClient("https://alcove.example", TOKEN, transport=transport).search(
            "capteur été", limit=5
        )
        self.assertIn("q=capteur+%C3%A9t%C3%A9", transport.requests[0]["url"])
        self.assertIn("limit=5", transport.requests[0]["url"])


class CommandTests(unittest.TestCase):
    def test_search_prints_names_and_excerpts(self):
        transport = FakeTransport(
            (
                200,
                [
                    {
                        "pad_id": PAD["id"],
                        "pad_name": "Notes",
                        "name_match": False,
                        "matches": [{"element_id": "", "text": "t", "excerpt": "un  extrait"}],
                    }
                ],
            )
        )
        code, out, _ = run(["search", "extrait"], transport)
        self.assertEqual(code, 0)
        self.assertIn("Notes", out)
        self.assertIn("un extrait", out)

    def test_search_no_results(self):
        code, out, _ = run(["search", "zzz"], FakeTransport((200, [])))
        self.assertEqual((code, "No pads matched" in out), (0, True))

    def test_capture_from_arguments_derives_title(self):
        transport = FakeTransport((201, PAD))
        code, out, _ = run(["capture", "Idée", "capteur", "LEGO"], transport)
        self.assertEqual(code, 0)
        body = transport.requests[0]["body"]
        self.assertEqual(body["display_name"], "Idée capteur LEGO")
        self.assertEqual(body["pad_type"], "document")
        self.assertEqual(body["content"], "Idée capteur LEGO")
        self.assertIn("Idempotency-Key", transport.requests[0]["headers"])
        self.assertIn(PAD["id"], out)

    def test_capture_from_stdin_with_explicit_title(self):
        transport = FakeTransport((201, PAD))
        code, _, _ = run(
            ["capture", "--title", "Journal"], transport, stdin="# Jour 1\n\nTexte.\n"
        )
        self.assertEqual(code, 0)
        body = transport.requests[0]["body"]
        self.assertEqual(body["display_name"], "Journal")
        self.assertEqual(body["content"], "# Jour 1\n\nTexte.")

    def test_capture_empty_input_is_usage_error(self):
        code, _, err = run(["capture"], FakeTransport(), stdin="  \n")
        self.assertEqual(code, 2)
        self.assertIn("Nothing to capture", err)

    def test_list_and_json_output(self):
        code, out, _ = run(["list"], FakeTransport((200, [PAD])))
        self.assertEqual(code, 0)
        self.assertIn("document", out)
        self.assertIn("Notes", out)
        code, out, _ = run(["ls", "--json"], FakeTransport((200, [PAD])))
        self.assertEqual(json.loads(out)[0]["id"], PAD["id"])

    def test_export_pad_markdown_default(self):
        response = {
            "pad": PAD,
            "content": {
                "pad_id": PAD["id"],
                "pad_type": "document",
                "updated_at": PAD["updated_at"],
                "data": {"content": "# Titre\n\nCorps.", "format": "markdown"},
            },
        }
        code, out, _ = run(["export", PAD["id"]], FakeTransport((200, response)))
        self.assertEqual(code, 0)
        self.assertIn("# Notes", out)
        self.assertIn("Corps.", out)

    def test_export_workspace_json_envelope(self):
        code, out, _ = run(["export"], FakeTransport((200, [PAD])))
        payload = json.loads(out)
        self.assertEqual(payload["format"], "alcove.cli-export/v1")
        self.assertEqual(payload["pads"][0]["id"], PAD["id"])

    def test_export_to_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "pads.md"
            code, out, _ = run(
                ["export", "--format", "markdown", "-o", str(target)],
                FakeTransport((200, [PAD])),
            )
            self.assertEqual(code, 0)
            self.assertEqual(out, "")
            self.assertIn("Notes", target.read_text(encoding="utf-8"))

    def test_whoami(self):
        me = {"id": "u1", "username": "guilhem", "email": "g@example.fr", "pads": [PAD]}
        code, out, _ = run(["whoami"], FakeTransport((200, me)))
        self.assertEqual(code, 0)
        self.assertIn("guilhem", out)
        self.assertIn("(1 pad)", out)

    def test_export_invalid_pad_id_is_usage_error_without_request(self):
        transport = FakeTransport()
        code, _, err = run(["export", "not-a-uuid"], transport)
        self.assertEqual(code, 2)
        self.assertIn("Invalid pad id", err)
        self.assertEqual(transport.requests, [])

    def test_missing_token_env_exits_2_with_hint(self):
        code, _, err = run(["list"], FakeTransport(), env={})
        self.assertEqual(code, 2)
        self.assertIn("ALCOVE_API_TOKEN", err)

    def test_config_file_provides_token_and_base_url(self):
        with tempfile.TemporaryDirectory() as tmp:
            config = Path(tmp) / "config.toml"
            config.write_text(
                'base_url = "https://from-config.example"\ntoken = "alcove_at_x_y"\n',
                encoding="utf-8",
            )
            transport = FakeTransport((200, []))
            code, _, _ = run(["--config", str(config), "list"], transport, env={})
            self.assertEqual(code, 0)
            self.assertTrue(
                transport.requests[0]["url"].startswith("https://from-config.example/")
            )
            self.assertEqual(
                transport.requests[0]["headers"]["Authorization"],
                "Bearer alcove_at_x_y",
            )

    def test_env_beats_config_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            config = Path(tmp) / "config.toml"
            config.write_text('token = "alcove_at_config_value"\n', encoding="utf-8")
            transport = FakeTransport((200, []))
            code, _, _ = run(["--config", str(config), "list"], transport)
            self.assertEqual(code, 0)
            self.assertEqual(
                transport.requests[0]["headers"]["Authorization"], f"Bearer {TOKEN}"
            )

    def test_global_flags_after_subcommand(self):
        transport = FakeTransport((200, []))
        code, _, _ = run(["list", "--base-url", "https://late.example"], transport)
        self.assertEqual(code, 0)
        self.assertTrue(transport.requests[0]["url"].startswith("https://late.example/"))

    def test_help_exits_zero(self):
        with self.assertRaises(SystemExit) as caught:
            run(["--help"], FakeTransport())
        self.assertEqual(caught.exception.code, 0)

    def test_network_error_exit_code(self):
        from alcove_cli.client import NetworkError

        def broken(method, url, headers, body):
            raise NetworkError("Could not reach Alcove")

        code, _, err = run(["list"], broken)
        self.assertEqual(code, 5)
        self.assertIn("Could not reach", err)


class RenderTests(unittest.TestCase):
    def test_kanban_markdown(self):
        response = {
            "pad": {**PAD, "pad_type": "kanban", "display_name": "Board"},
            "content": {
                "pad_type": "kanban",
                "data": {
                    "columns": [
                        {"id": "c1", "title": "À faire", "cards": [{"title": "Carte A"}]},
                        {"id": "c2", "title": "Terminé", "cards": []},
                    ]
                },
            },
        }
        out = render_pad_markdown(response)
        self.assertIn("## À faire", out)
        self.assertIn("- Carte A", out)

    def test_canvas_text_elements(self):
        response = {
            "pad": {**PAD, "pad_type": "canvas"},
            "content": {
                "pad_type": "canvas",
                "data": {
                    "elements": [
                        {"type": "text", "text": "Bonjour"},
                        {"type": "rectangle"},
                    ]
                },
            },
        }
        self.assertIn("Bonjour", render_pad_markdown(response))

    def test_unknown_shape_falls_back_to_json(self):
        response = {
            "pad": {**PAD, "pad_type": "database"},
            "content": {"pad_type": "database", "data": {"columns": [], "rows": [{"a": 1}]}},
        }
        out = render_pad_markdown(response)
        self.assertIn("```json", out)
        self.assertIn('"a": 1', out)

    def test_document_export_separates_metadata_from_body(self):
        response = {
            "pad": PAD,
            "content": {
                "pad_type": "document",
                "data": {"content": "Corps du pad.", "format": "markdown"},
            },
        }
        out = render_pad_markdown(response)
        self.assertIn("- Type: document\n", out)
        self.assertIn("\n\nCorps du pad.\n", out)

    def test_workspace_index(self):
        out = render_workspace_markdown([PAD])
        self.assertIn("1 pad(s)", out)
        self.assertIn(PAD["id"], out)

    def test_derive_title_strips_heading_and_truncates(self):
        self.assertEqual(derive_title("# Mon titre\n\nCorps", None), "Mon titre")
        self.assertEqual(len(derive_title("x" * 200, None)), 100)
        self.assertEqual(derive_title("corps", " Explicite "), "Explicite")


class PackagingTests(unittest.TestCase):
    def test_pyproject_declares_console_script_and_no_dependencies(self):
        import tomllib

        pyproject = Path(__file__).resolve().parents[1] / "pyproject.toml"
        data = tomllib.loads(pyproject.read_text(encoding="utf-8"))
        self.assertEqual(data["project"]["scripts"]["alcove"], "alcove_cli.main:main_entry")
        self.assertEqual(data["project"]["dependencies"], [])


if __name__ == "__main__":
    unittest.main()
