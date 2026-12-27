"""Unit and stdio JSON-RPC tests for YouTube Transcript MCP & Automation Starter Pack."""
from __future__ import annotations

import json
import pathlib
import subprocess
import sys
import unittest

REPO = pathlib.Path(__file__).resolve().parents[1]


class TestPackServer(unittest.TestCase):
    def test_glama_and_registry_manifests_valid(self) -> None:
        glama = json.loads((REPO / "glama.json").read_text(encoding="utf-8"))
        self.assertEqual(glama["$schema"], "https://glama.ai/mcp/schemas/server.json")
        self.assertIn("benthepythondev00", glama["maintainers"])
        srv = json.loads((REPO / "server.json").read_text(encoding="utf-8"))
        self.assertEqual(srv["name"], "io.github.benthepythondev00/feedrail-youtube-transcript-mcp")
        self.assertEqual(srv["websiteUrl"], "https://getfeedrail.com/store/packs/youtube-transcript-mcp-pack")
        self.assertEqual(srv["repository"]["url"], "https://github.com/benthepythondev00/feedrail-youtube-transcript-mcp")
        self.assertEqual(srv["version"], "1.0.0")
        self.assertLessEqual(len(srv["description"]), 100)

    def test_stdio_jsonrpc_handshake_and_sample_call(self) -> None:
        sample = json.loads((REPO / "sample_payload.json").read_text(encoding="utf-8"))
        sample["id"] = 3
        requests = [
            {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}},
            {"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}},
            sample,
        ]
        proc = subprocess.run(
            [sys.executable, str(REPO / "mcp_server.py")],
            input="\n".join(json.dumps(r) for r in requests) + "\n",
            capture_output=True, text=True, timeout=15, check=True,
        )
        lines = [json.loads(line) for line in proc.stdout.splitlines() if line.strip()]
        self.assertEqual(len(lines), 3)
        tools = [tool["name"] for tool in lines[1]["result"]["tools"]]
        self.assertEqual(tools, ["fetch_youtube_transcript", "normalize_records", "export_csv_diff"])
        self.assertFalse(lines[2]["result"].get("isError"))


if __name__ == "__main__":
    unittest.main()
