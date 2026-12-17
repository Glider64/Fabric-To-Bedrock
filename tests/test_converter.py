"""Automated tests for Fabric-to-Bedrock analyzer, converter, and CLI."""

from __future__ import annotations

import io
import json
import struct
import tempfile
import unittest
import zipfile
from pathlib import Path

from fabric_to_bedrock.cli import main as cli_main
from fabric_to_bedrock.geyser_mapper import convert_fabric_mods
from fabric_to_bedrock.jar_inspector import analyze_fabric_jar, extract_class_utf8_strings
from fabric_to_bedrock.models import CompatibilityTier, ConversionMode


def _build_synthetic_class_bytes(utf8_entries: list[str]) -> bytes:
    """Build minimal valid JVM class constant pool with Utf8 and Long entries."""
    # Constant pool count = 1 (base) + len(utf8_entries) + 2 (one Long takes 2 slots)
    cp_count = 1 + len(utf8_entries) + 2
    buf = bytearray()
    buf.extend(b"\xCA\xFE\xBA\xBE")  # magic
    buf.extend(struct.pack(">HHH", 0, 61, cp_count))
    # Insert a Long entry (tag 5, consumes slots 1 and 2) to verify slot skipping
    buf.append(5)
    buf.extend(struct.pack(">q", 123456789))
    for s in utf8_entries:
        raw = s.encode("utf-8")
        buf.append(1)
        buf.extend(struct.pack(">H", len(raw)))
        buf.extend(raw)
    buf.extend(b"\x00\x21\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00")
    return bytes(buf)


def _create_sample_content_mod(path: Path) -> Path:
    with zipfile.ZipFile(path, "w") as zf:
        zf.writestr(
            "fabric.mod.json",
            json.dumps(
                {
                    "schemaVersion": 1,
                    "id": "rubycraft",
                    "version": "1.2.0",
                    "name": "Ruby Craft",
                    "environment": "*",
                    "entrypoints": {"main": ["com.example.rubycraft.RubyCraftMod"]},
                    "mixins": ["rubycraft.mixins.json"],
                    "icon": "assets/rubycraft/icon.png",
                }
            ),
        )
        zf.writestr(
            "rubycraft.mixins.json",
            json.dumps({"required": True, "mixins": ["ExampleServerMixin"], "client": []}),
        )
        zf.writestr(
            "com/example/rubycraft/RubyCraftMod.class",
            _build_synthetic_class_bytes(["Registries.ITEM", "Registries.BLOCK"]),
        )
        # 1x1 dummy PNG header bytes
        png_stub = b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR"
        zf.writestr("assets/rubycraft/icon.png", png_stub)
        zf.writestr("assets/rubycraft/textures/item/ruby_sword.png", png_stub)
        zf.writestr("assets/rubycraft/textures/block/ruby_pedestal.png", png_stub)
        zf.writestr(
            "assets/rubycraft/models/item/ruby_sword.json",
            json.dumps(
                {
                    "parent": "minecraft:item/handheld",
                    "textures": {"layer0": "rubycraft:item/ruby_sword"},
                }
            ),
        )
        zf.writestr(
            "assets/rubycraft/models/block/ruby_pedestal.json",
            json.dumps(
                {
                    "textures": {"all": "rubycraft:block/ruby_pedestal"},
                    "elements": [
                        {"from": [2, 0, 2], "to": [14, 12, 14]},
                    ],
                }
            ),
        )
        zf.writestr(
            "assets/rubycraft/lang/en_us.json",
            json.dumps(
                {
                    "item.rubycraft.ruby_sword": "Ruby Sword",
                    "block.rubycraft.ruby_pedestal": "Ruby Pedestal",
                }
            ),
        )
        zf.writestr("assets/rubycraft/sounds/ruby_chime.ogg", b"OggS\x00\x02")
        zf.writestr(
            "assets/rubycraft/sounds.json",
            json.dumps({"chime": {"sounds": ["rubycraft:ruby_chime"]}}),
        )
        zf.writestr(
            "data/rubycraft/recipe/ruby_sword.json",
            json.dumps(
                {
                    "type": "minecraft:crafting_shaped",
                    "pattern": ["R", "R", "S"],
                    "key": {"R": {"item": "rubycraft:ruby"}, "S": {"item": "minecraft:stick"}},
                    "result": {"id": "rubycraft:ruby_sword", "count": 1},
                }
            ),
        )
        zf.writestr(
            "data/rubycraft/recipes/ruby_dust.json",
            json.dumps(
                {
                    "type": "minecraft:crafting_shapeless",
                    "ingredients": [{"item": "rubycraft:ruby"}],
                    "result": {"item": "rubycraft:ruby_dust", "count": 2},
                }
            ),
        )
    return path


def _create_client_only_mod(path: Path) -> Path:
    with zipfile.ZipFile(path, "w") as zf:
        zf.writestr(
            "fabric.mod.json",
            json.dumps(
                {
                    "schemaVersion": 1,
                    "id": "fancyhud",
                    "version": "2.0.0",
                    "name": "Fancy HUD",
                    "environment": "client",
                    "entrypoints": {"client": ["com.example.fancyhud.ClientInit"]},
                    "mixins": [{"config": "fancyhud.client.mixins.json", "environment": "client"}],
                }
            ),
        )
        zf.writestr(
            "fancyhud.client.mixins.json",
            json.dumps({"client": ["HudRenderMixin", "ChatScreenMixin"]}),
        )
        zf.writestr(
            "com/example/fancyhud/ClientInit.class",
            _build_synthetic_class_bytes(
                [
                    "net/minecraft/client/gui/screens/Screen",
                    "GeoEntityRenderer",
                    "ClientPlayNetworking",
                ]
            ),
        )
    return path


def _create_server_only_mod(path: Path) -> Path:
    with zipfile.ZipFile(path, "w") as zf:
        zf.writestr(
            "fabric.mod.json",
            json.dumps(
                {
                    "schemaVersion": 1,
                    "id": "tpsguard",
                    "version": "1.0.1",
                    "name": "TPS Guard",
                    "environment": "server",
                    "entrypoints": {"server": ["com.example.tpsguard.ServerMod"]},
                }
            ),
        )
    return path


class FabricToBedrockTests(unittest.TestCase):
    def test_constant_pool_parser(self) -> None:
        raw = _build_synthetic_class_bytes(["HelloWorld", "GeoRenderer"])
        strings = extract_class_utf8_strings(raw)
        self.assertEqual(strings, ["HelloWorld", "GeoRenderer"])

    def test_analyze_tiers_and_non_fabric_rejection(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            content_jar = _create_sample_content_mod(tmp_path / "rubycraft.jar")
            client_jar = _create_client_only_mod(tmp_path / "fancyhud.jar")
            server_jar = _create_server_only_mod(tmp_path / "tpsguard.jar")

            bad_jar = tmp_path / "not_fabric.jar"
            with zipfile.ZipFile(bad_jar, "w") as zf:
                zf.writestr("META-INF/MANIFEST.MF", "Manifest-Version: 1.0\n")

            a_content = analyze_fabric_jar(content_jar)
            self.assertEqual(a_content.findings.tier, CompatibilityTier.ASSETS_CONVERTIBLE)
            self.assertEqual(a_content.findings.common_mixins, 1)
            self.assertTrue(a_content.findings.registers_items)
            self.assertTrue(a_content.findings.registers_blocks)

            a_client = analyze_fabric_jar(client_jar)
            self.assertEqual(a_client.findings.tier, CompatibilityTier.CLIENT_ONLY_UNSUPPORTED)
            self.assertEqual(a_client.findings.client_mixins, 2)
            self.assertTrue(a_client.findings.has_custom_screens)
            self.assertTrue(a_client.findings.has_custom_renderers)
            self.assertTrue(a_client.findings.has_custom_networking)

            a_server = analyze_fabric_jar(server_jar)
            self.assertEqual(a_server.findings.tier, CompatibilityTier.SERVER_ONLY_COMPATIBLE)

            with self.assertRaises(ValueError):
                analyze_fabric_jar(bad_jar)

    def test_geyser_pack_conversion(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            content_jar = _create_sample_content_mod(tmp_path / "rubycraft.jar")
            out_dir = tmp_path / "out_geyser"

            res = convert_fabric_mods(
                jar_paths=[content_jar],
                output_dir=out_dir,
                mode=ConversionMode.GEYSER_PACK,
                pack_name="TestGeyserPack",
            )

            self.assertIsNotNone(res.mcpack_path)
            assert res.mcpack_path is not None
            self.assertTrue(res.mcpack_path.exists())
            self.assertIsNone(res.mcaddon_path)
            self.assertEqual(res.converted_items, 1)
            self.assertEqual(res.converted_blocks, 1)
            self.assertEqual(res.converted_geometries, 1)
            self.assertEqual(res.converted_textures, 2)
            self.assertEqual(res.converted_sounds, 1)

            with zipfile.ZipFile(res.mcpack_path, "r") as zf:
                names = set(zf.namelist())
                self.assertIn("manifest.json", names)
                self.assertIn("pack_icon.png", names)
                self.assertIn("textures/item_texture.json", names)
                self.assertIn("textures/terrain_texture.json", names)
                self.assertIn("blocks.json", names)
                self.assertIn("models/blocks/rubycraft_ruby_pedestal.geo.json", names)
                self.assertIn("texts/en_US.lang", names)
                self.assertIn("sounds/sound_definitions.json", names)
                self.assertIn("sounds/rubycraft/ruby_chime.ogg", names)

                geo = json.loads(zf.read("models/blocks/rubycraft_ruby_pedestal.geo.json"))
                cube = geo["minecraft:geometry"][0]["bones"][0]["cubes"][0]
                self.assertEqual(cube["origin"], [-6.0, 0.0, -6.0])
                self.assertEqual(cube["size"], [12.0, 12.0, 12.0])

                lang_text = zf.read("texts/en_US.lang").decode("utf-8")
                self.assertIn("item.rubycraft:ruby_sword.name=Ruby Sword", lang_text)
                self.assertIn("tile.rubycraft:ruby_pedestal.name=Ruby Pedestal", lang_text)

            mapping_file = out_dir / "geyser_mappings" / "rubycraft_mappings.json"
            self.assertTrue(mapping_file.exists())
            mapping = json.loads(mapping_file.read_text(encoding="utf-8"))
            self.assertEqual(mapping["items"][0]["display_name"], "Ruby Sword")
            self.assertTrue((out_dir / "conversion_report.md").exists())
            self.assertTrue((out_dir / "conversion_report.json").exists())

    def test_standalone_mcaddon_and_cli(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            mods_dir = tmp_path / "mods"
            mods_dir.mkdir()
            _create_sample_content_mod(mods_dir / "rubycraft.jar")
            _create_server_only_mod(mods_dir / "tpsguard.jar")
            out_dir = tmp_path / "out_mcaddon"

            rc_analyze = cli_main(["analyze", str(mods_dir)])
            self.assertEqual(rc_analyze, 0)

            rc_convert = cli_main(
                [
                    "convert",
                    str(mods_dir),
                    "-o",
                    str(out_dir),
                    "-m",
                    "mcaddon",
                    "-n",
                    "RubyStandalone",
                ]
            )
            self.assertEqual(rc_convert, 0)

            mcaddon = out_dir / "RubyStandalone.mcaddon"
            self.assertTrue(mcaddon.exists())
            with zipfile.ZipFile(mcaddon, "r") as zf:
                names = set(zf.namelist())
                self.assertIn("resource_pack/manifest.json", names)
                self.assertIn("behavior_pack/manifest.json", names)
                self.assertIn("behavior_pack/items/rubycraft_ruby_sword.json", names)
                self.assertIn("behavior_pack/blocks/rubycraft_ruby_pedestal.json", names)
                self.assertIn("behavior_pack/recipes/rubycraft_ruby_sword.json", names)
                self.assertIn("behavior_pack/recipes/rubycraft_ruby_dust.json", names)

                shaped = json.loads(zf.read("behavior_pack/recipes/rubycraft_ruby_sword.json"))
                self.assertEqual(shaped["minecraft:recipe_shaped"]["result"]["item"], "rubycraft:ruby_sword")

    def test_advanced_conversion_features(self) -> None:
        def _png_header(w: int, h: int) -> bytes:
            return b"\x89PNG\r\n\x1a\n" + struct.pack(">I", 13) + b"IHDR" + struct.pack(">II", w, h) + b"\x08\x06\x00\x00\x00"

        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            mod_jar = tmp_path / "advmod.jar"
            sub_buf = io.BytesIO()
            with zipfile.ZipFile(sub_buf, "w") as szf:
                szf.writestr("fabric.mod.json", json.dumps({"schemaVersion": 1, "id": "advsub", "version": "1.0.0"}))
                szf.writestr("assets/advsub/textures/item/sub_apple.png", _png_header(16, 16))
                szf.writestr(
                    "assets/advsub/models/item/sub_apple.json",
                    json.dumps({"textures": {"layer0": "advsub:item/sub_apple"}}),
                )

            with zipfile.ZipFile(mod_jar, "w") as zf:
                zf.writestr(
                    "fabric.mod.json",
                    json.dumps(
                        {
                            "schemaVersion": 1,
                            "id": "advmod",
                            "version": "1.0.0",
                            "name": "Advanced Mod",
                            "environment": "*",
                            "entrypoints": {"main": ["com.example.advmod.Main"]},
                        }
                    ),
                )
                zf.writestr(
                    "com/example/advmod/Main.class",
                    _build_synthetic_class_bytes(
                        ["net/minecraft/client/gui/screens/Screen", "Registries.ENTITY_TYPE"]
                    ),
                )
                zf.writestr("META-INF/jars/advsub.jar", sub_buf.getvalue())
                zf.writestr("assets/advmod/textures/block/glow_lamp.png", _png_header(16, 64))
                zf.writestr(
                    "assets/advmod/textures/block/glow_lamp.png.mcmeta",
                    json.dumps({"animation": {"frametime": 4}}),
                )
                zf.writestr("assets/advmod/textures/item/ruby_helmet.png", _png_header(16, 16))
                zf.writestr("assets/advmod/textures/entity/ruby_golem.png", _png_header(64, 64))
                zf.writestr(
                    "assets/advmod/models/block/base_cube.json",
                    json.dumps(
                        {
                            "textures": {"all": "advmod:block/glow_lamp"},
                            "elements": [{"from": [0, 0, 0], "to": [16, 16, 16]}],
                        }
                    ),
                )
                zf.writestr(
                    "assets/advmod/models/block/lamp_variant.json",
                    json.dumps({"parent": "advmod:block/base_cube"}),
                )
                zf.writestr(
                    "assets/advmod/blockstates/glow_lamp.json",
                    json.dumps({"variants": {"": {"model": "advmod:block/lamp_variant"}}}),
                )
                zf.writestr(
                    "assets/advmod/models/item/ruby_helmet.json",
                    json.dumps({"textures": {"layer0": "advmod:item/ruby_helmet"}}),
                )
                zf.writestr(
                    "assets/advmod/lang/en_us.json",
                    json.dumps({"entity.advmod.ruby_golem": "Ruby Golem"}),
                )
                zf.writestr(
                    "data/advmod/recipe/smelt_ruby.json",
                    json.dumps(
                        {
                            "type": "minecraft:smelting",
                            "ingredient": {"item": "advmod:raw_ruby"},
                            "result": {"id": "advmod:ruby"},
                        }
                    ),
                )
                zf.writestr(
                    "data/advmod/recipe/smith_helmet.json",
                    json.dumps(
                        {
                            "type": "minecraft:smithing_transform",
                            "template": "minecraft:netherite_upgrade_smithing_template",
                            "base": "minecraft:diamond_helmet",
                            "addition": "advmod:ruby",
                            "result": {"id": "advmod:ruby_helmet"},
                        }
                    ),
                )
                zf.writestr(
                    "data/advmod/loot_table/blocks/glow_lamp.json",
                    json.dumps(
                        {
                            "type": "minecraft:block",
                            "pools": [
                                {"rolls": 1, "entries": [{"type": "minecraft:item", "name": "advmod:glow_lamp"}]}
                            ],
                        }
                    ),
                )

            out_dir = tmp_path / "adv_out"
            res = convert_fabric_mods(
                jar_paths=[mod_jar],
                output_dir=out_dir,
                mode=ConversionMode.STANDALONE_MCADDON,
                pack_name="AdvPack",
            )

            self.assertEqual(res.converted_animations, 1)
            self.assertEqual(res.converted_entities, 1)
            self.assertEqual(res.converted_recipes, 2)
            self.assertEqual(res.converted_loot_tables, 1)
            self.assertIsNotNone(res.bridge_dir)
            self.assertTrue((out_dir / "bedrock_bridge_template" / "BedrockCompatBridge.java").exists())
            self.assertTrue((out_dir / "server_deployment_checklist.md").exists())
            self.assertTrue((out_dir / "geyser_mappings" / "geyser_custom_items_v2.json").exists())

            assert res.mcaddon_path is not None
            with zipfile.ZipFile(res.mcaddon_path, "r") as zf:
                names = set(zf.namelist())
                self.assertIn("resource_pack/textures/flipbook_textures.json", names)
                self.assertIn("resource_pack/entity/advmod_ruby_golem.entity.json", names)
                self.assertIn("resource_pack/textures/advsub/item/sub_apple.png", names)
                self.assertIn("behavior_pack/entities/advmod_ruby_golem.json", names)
                self.assertIn("behavior_pack/loot_tables/blocks/advmod_glow_lamp.json", names)
                self.assertIn("behavior_pack/recipes/advmod_smelt_ruby.json", names)
                self.assertIn("behavior_pack/recipes/advmod_smith_helmet.json", names)

                helmet = json.loads(zf.read("behavior_pack/items/advmod_ruby_helmet.json"))
                self.assertEqual(helmet["minecraft:item"]["components"]["minecraft:wearable"]["slot"], "slot.armor.head")

                apple = json.loads(zf.read("behavior_pack/items/advmod_sub_apple.json"))
                self.assertIn("minecraft:food", apple["minecraft:item"]["components"])

                lamp = json.loads(zf.read("behavior_pack/blocks/advmod_glow_lamp.json"))
                self.assertEqual(lamp["minecraft:block"]["components"]["minecraft:light_emission"], 12)


if __name__ == "__main__":
    unittest.main()
