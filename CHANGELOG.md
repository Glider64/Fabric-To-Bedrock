# Changelog

All notable changes to **Fabric-to-Bedrock Studio** will be documented in this file.

## [v0.2.0] - 2026-12-17

### Added
- **Animated Textures (`flipbook_textures.json`)**: Parses `.png.mcmeta` animation timings and PNG IHDR dimensions to generate Bedrock flipbooks.
- **Model `parent` Inheritance & `blockstates/` Resolution**: Resolves parent models, inherits textures/elements, detects `handheld` items, and discovers variant/multipart block models.
- **Nested Jar-in-Jar (JiJ) Extraction**: Automatically extracts bundled assets and data from `META-INF/jars/*.jar` sub-mods.
- **Entity Resource & Behavior Stubs**: Generates Bedrock `entity/*.entity.json`, `render_controllers/`, and behavior entity stubs from entity textures & `entity.*` translations.
- **Expanded Recipes & Block Loot Tables**: Supports smelting, blasting, smoking, campfire cooking, stonecutting, smithing transform, and block loot table conversion in `.mcaddon` mode.
- **Smart Item & Block Components**: Infers `hand_equipped`, `wearable` armor slots, `food`, and `light_emission` components.
- **Geyser v2 Mappings, Floodgate Bridge & Server Checklist**: Generates `geyser_custom_items_v2.json`, starter `bedrock_bridge_template/BedrockCompatBridge.java` (Floodgate + Cumulus Form), and `server_deployment_checklist.md`.
- **GUI Enhancements**: Added fix recommendations in Mod Inspector, **Open Checklist** button, and detailed conversion stats.

## [v0.1.0] - 2026-12-16

### Added
- **Fabric Mod & Bytecode Compatibility Analyzer** (`jar_inspector.py`):
  - Parses `fabric.mod.json` metadata, entrypoints, environment, and client/common/server mixin configs.
  - Scans JVM `.class` constant pools for custom `Screen` GUIs, custom renderers/shaders/GeckoLib, `CustomPayload` networking, item/block/entity registries, and Geyser/Floodgate APIs.
  - Classifies mods into `SERVER_ONLY_COMPATIBLE`, `ASSETS_CONVERTIBLE`, `PARTIAL_CUSTOM_LOGIC`, or `CLIENT_ONLY_UNSUPPORTED`.
- **Bedrock Resource Pack Converter (`.mcpack`)** (`asset_converter.py`):
  - Converts PNG textures (`item_texture.json`, `terrain_texture.json`, `blocks.json`), block cube elements (`minecraft:geometry` `.geo.json`), `lang/*.json` (`texts/*.lang`), and `sounds.json` + `.ogg` audio (`sound_definitions.json`).
- **Geyser Mappings & Optional Standalone `.mcaddon`** (`geyser_mapper.py`):
  - Outputs per-mod `geyser_mappings/<modid>_mappings.json`, `conversion_report.md`, and `conversion_report.json`.
  - Optional `mcaddon` mode generating a Behavior Pack with basic items, blocks, and converted shaped/shapeless crafting recipes.
- **Direct Modrinth Support** (`modrinth.py`):
  - Search Fabric mods via Modrinth v2 API, resolve/download `.jar` files from URLs/slugs with SHA-512/SHA-1 verification, and import `.mrpack` modpacks.
- **Desktop GUI & CLI** (`gui.py`, `cli.py`, `run_gui.bat`):
  - Dark-themed Tkinter studio with compatibility matrix, Mod Inspector tab, Activity Log, Geyser Setup Guide, and Modrinth browser dialog.
- **MIT License & Automated Tests** (`LICENSE`, `tests/`).
