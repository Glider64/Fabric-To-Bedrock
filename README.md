# Fabric-to-Bedrock Converter & Compatibility Analyzer

A zero-dependency Python desktop GUI and CLI tool that inspects Java **Fabric** `.jar` mods and converts their assets and definitions for **Bedrock Edition** (built primarily for **Fabric + Geyser + Floodgate** servers, with an optional standalone `.mcaddon` exporter for simple static items, blocks, and crafting recipes).

## What It Does

1. **Mod & Bytecode Compatibility Analyzer (`jar_inspector.py`)**
   - Reads `fabric.mod.json` (mod ID, version, environment, entrypoints, mixin configs).
   - Scans JVM `.class` constant pools to detect client-only `Screen` GUIs, custom renderers/shaders/GeckoLib, custom `CustomPayload` networking, item/block/entity registries, and Geyser/Floodgate references.
   - Classifies each mod into `SERVER_ONLY_COMPATIBLE`, `ASSETS_CONVERTIBLE`, `PARTIAL_CUSTOM_LOGIC`, or `CLIENT_ONLY_UNSUPPORTED`.

2. **Bedrock Resource Pack Builder (`.mcpack`) (`asset_converter.py`)**
   - Extracts PNG textures into `textures/<modid>/...` and generates `item_texture.json`, `terrain_texture.json`, and `blocks.json`.
   - Converts Java block model `elements` into Bedrock `minecraft:geometry` `.geo.json` files.
   - Converts `lang/*.json` into Bedrock `texts/*.lang` and `languages.json`.
   - Copies `.ogg` sounds and converts `sounds.json` into `sounds/sound_definitions.json`.
   - Packages everything with deterministic UUIDv5 IDs in `manifest.json` into `<PackName>.mcpack`.

3. **Geyser Mapping & Optional Standalone `.mcaddon` (`geyser_mapper.py`)**
   - Generates per-mod `geyser_mappings/<modid>_mappings.json` and detailed `conversion_report.md` / `conversion_report.json`.
   - In `mcaddon` mode, also generates a Bedrock Behavior Pack (`items/`, `blocks/`, and converted shaped/shapeless crafting `recipes/`) bundled into `<PackName>.mcaddon`.

> **Technical Boundary:** Java bytecode, Mixins, custom `Screen` GUIs, and Java/OpenGL shaders are **not** transpiled into Bedrock C++/JS. On a Fabric + Geyser + Floodgate server, server-side Java mod logic runs on Fabric while Bedrock clients receive the converted `.mcpack`.

## Usage

### Desktop GUI
Double-click `run_gui.bat` or run:
```powershell
python -m fabric_to_bedrock gui
```

### CLI
Analyze a local mods folder, `.mrpack`, or Modrinth mod:
```powershell
python -m fabric_to_bedrock analyze C:\path\to\mods
python -m fabric_to_bedrock analyze https://modrinth.com/mod/fabric-api
python -m fabric_to_bedrock analyze modrinth:fabric-api --mc-version 1.21.1
```

Convert local mods into a Geyser `.mcpack` + mappings + compatibility report:
```powershell
python -m fabric_to_bedrock convert C:\path\to\mods -o C:\path\to\output -m geyser
```

Convert local mods into a standalone `.mcaddon` (assets + basic items/blocks/recipes):
```powershell
python -m fabric_to_bedrock convert C:\path\to\mods -o C:\path\to\output -m mcaddon
```

### Direct Modrinth Support
Search Fabric mods on Modrinth:
```powershell
python -m fabric_to_bedrock modrinth search "sodium" --mc-version 1.21.1
```

Download & analyze directly from Modrinth (slugs, URLs, or `.mrpack` modpacks):
```powershell
python -m fabric_to_bedrock modrinth analyze fabric-api https://modrinth.com/mod/lithium --mc-version 1.21.1
```

Download & convert directly from Modrinth:
```powershell
python -m fabric_to_bedrock modrinth convert fabric-api some-content-mod -o C:\path\to\output -m geyser --mc-version 1.21.1
python -m fabric_to_bedrock convert C:\path\to\modpack.mrpack -o C:\path\to\output -m geyser
```

## Tests
```powershell
python -m unittest discover -s tests -v
```

## License
Licensed under the [MIT License](LICENSE). Contributions and pull requests are welcome!
