"""Unit and integration tests for Modrinth API client, .mrpack support, and CLI integration."""

from __future__ import annotations

import hashlib
import io
import json
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest import mock

from fabric_to_bedrock.cli import main as cli_main
from fabric_to_bedrock.modrinth import (
    download_from_mrpack,
    download_modrinth_mod,
    parse_modrinth_ref,
    search_modrinth_fabric,
)


def _make_sample_jar_bytes() -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr(
            "fabric.mod.json",
            json.dumps(
                {
                    "schemaVersion": 1,
                    "id": "modrinthdemo",
                    "version": "1.0.0",
                    "name": "Modrinth Demo",
                    "environment": "*",
                }
            ),
        )
        zf.writestr("assets/modrinthdemo/textures/item/gem.png", b"\x89PNG\r\n\x1a\n")
        zf.writestr(
            "assets/modrinthdemo/models/item/gem.json",
            json.dumps({"textures": {"layer0": "modrinthdemo:item/gem"}}),
        )
    return buf.getvalue()


class _FakeResponse:
    def __init__(self, data: bytes) -> None:
        self._data = data

    def read(self) -> bytes:
        return self._data

    def __enter__(self) -> _FakeResponse:
        return self

    def __exit__(self, *_args: object) -> None:
        return None


class ModrinthTests(unittest.TestCase):
    def test_parse_modrinth_ref(self) -> None:
        self.assertEqual(parse_modrinth_ref("https://modrinth.com/mod/sodium"), ("sodium", None))
        self.assertEqual(
            parse_modrinth_ref("https://modrinth.com/mod/fabric-api/version/0.100.0"),
            ("fabric-api", "0.100.0"),
        )
        self.assertEqual(parse_modrinth_ref("modrinth:lithium@mc1.21"), ("lithium", "mc1.21"))
        self.assertIsNone(parse_modrinth_ref("C:/mods/test.jar"))

    def test_search_and_download_with_hash_check(self) -> None:
        jar_bytes = _make_sample_jar_bytes()
        sha512 = hashlib.sha512(jar_bytes).hexdigest()

        search_payload = json.dumps(
            {
                "hits": [
                    {
                        "project_id": "abc123",
                        "slug": "modrinthdemo",
                        "title": "Modrinth Demo",
                        "description": "Demo Fabric mod",
                        "downloads": 4200,
                        "client_side": "required",
                        "server_side": "required",
                        "versions": ["1.21.1"],
                        "categories": ["fabric"],
                    }
                ]
            }
        ).encode("utf-8")

        versions_payload = json.dumps(
            [
                {
                    "id": "ver1",
                    "version_number": "1.0.0",
                    "version_type": "release",
                    "game_versions": ["1.21.1"],
                    "files": [
                        {
                            "filename": "modrinthdemo-1.0.0.jar",
                            "primary": True,
                            "url": "https://cdn.modrinth.com/data/abc123/versions/ver1/modrinthdemo-1.0.0.jar",
                            "hashes": {"sha512": sha512},
                        }
                    ],
                }
            ]
        ).encode("utf-8")

        def fake_urlopen(req, timeout=20.0):
            url = req.full_url if hasattr(req, "full_url") else str(req)
            if "/v2/search" in url:
                return _FakeResponse(search_payload)
            if "/v2/project/modrinthdemo/version" in url:
                return _FakeResponse(versions_payload)
            if "cdn.modrinth.com" in url:
                return _FakeResponse(jar_bytes)
            raise AssertionError(f"Unexpected URL: {url}")

        with tempfile.TemporaryDirectory() as tmp:
            out_dir = Path(tmp) / "out"
            with mock.patch("urllib.request.urlopen", side_effect=fake_urlopen):
                hits = search_modrinth_fabric("demo", mc_version="1.21.1")
                self.assertEqual(len(hits), 1)
                self.assertEqual(hits[0].slug, "modrinthdemo")

                jar_path, resolved = download_modrinth_mod(
                    "https://modrinth.com/mod/modrinthdemo",
                    Path(tmp) / "dl",
                    mc_version="1.21.1",
                )
                self.assertTrue(jar_path.exists())
                self.assertEqual(resolved.version_number, "1.0.0")

                rc = cli_main(
                    [
                        "modrinth",
                        "convert",
                        "modrinthdemo",
                        "-o",
                        str(out_dir),
                        "-m",
                        "geyser",
                        "--mc-version",
                        "1.21.1",
                    ]
                )
                self.assertEqual(rc, 0)
                self.assertTrue((out_dir / "FabricToBedrockPack.mcpack").exists())
                self.assertTrue((out_dir / "geyser_mappings" / "modrinthdemo_mappings.json").exists())

    def test_mrpack_download(self) -> None:
        jar_bytes = _make_sample_jar_bytes()
        sha1 = hashlib.sha1(jar_bytes).hexdigest()

        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            mrpack_path = tmp_path / "pack.mrpack"
            with zipfile.ZipFile(mrpack_path, "w") as zf:
                zf.writestr(
                    "modrinth.index.json",
                    json.dumps(
                        {
                            "formatVersion": 1,
                            "name": "Test Pack",
                            "files": [
                                {
                                    "path": "mods/modrinthdemo-1.0.0.jar",
                                    "hashes": {"sha1": sha1},
                                    "env": {"client": "required", "server": "required"},
                                    "downloads": ["https://cdn.modrinth.com/demo.jar"],
                                },
                                {
                                    "path": "mods/clientonly-1.0.0.jar",
                                    "hashes": {"sha1": sha1},
                                    "env": {"client": "required", "server": "unsupported"},
                                    "downloads": ["https://cdn.modrinth.com/client.jar"],
                                },
                            ],
                        }
                    ),
                )

            with mock.patch(
                "urllib.request.urlopen",
                side_effect=lambda req, timeout=60.0: _FakeResponse(jar_bytes),
            ):
                jars = download_from_mrpack(
                    mrpack_path,
                    tmp_path / "dl",
                    include_client_only=False,
                )
                self.assertEqual(len(jars), 1)
                self.assertEqual(jars[0].name, "modrinthdemo-1.0.0.jar")


if __name__ == "__main__":
    unittest.main()
