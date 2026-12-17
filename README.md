# Fabric-to-Bedrock Studio

An open-source, zero-dependency Python desktop GUI & CLI tool that analyzes Java **Fabric** `.jar` mods, downloads mods directly from **Modrinth** (`.jar` or `.mrpack`), and converts assets and definitions for **Minecraft Bedrock Edition** via **Geyser + Floodgate** (or exports a standalone `.mcaddon` for simple items, blocks, and recipes).

---

## Requirements
- **Python 3.10+** (standard library only — `tkinter` included with standard Python on Windows/macOS)
- No `pip install` packages required.

---

## Quick Start (Download & Launch)

1. Download the latest portable ZIP from **GitHub Releases** (or clone this repo):
   ```powershell
   git clone https://github.com/Glider64/Fabric-To-Bedrock.git
   cd Fabric-To-Bedrock
   ```
2. **Launch the Desktop GUI:**
   - Double-click **`run_gui.bat`** (Windows), or run:
     ```powershell
     python -m fabric_to_bedrock gui
     ```

## Key Features
- **Full Fabric Asset Pipeline (`.mcpack`):** Converts PNG textures, animated `.png.mcmeta` flipbooks (`flipbook_textures.json`), item/block model `parent` inheritance, `blockstates/*.json`, custom block geometry (`.geo.json`), entity resource stubs, `lang/*.json` (including `entity.*`), and `sounds.json` + `.ogg` audio.
- **Nested Jar-in-Jar (JiJ) Extraction:** Automatically extracts bundled assets/data from `META-INF/jars/*.jar` sub-mods.
- **Geyser + Floodgate Output:** Produces `geyser_mappings/<modid>_mappings.json`, `geyser_custom_items_v2.json`, `server_deployment_checklist.md`, and a starter Floodgate/Cumulus `bedrock_bridge_template/` whenever mods use Java `Screen` GUIs or `CustomPayload` packets.
- **Standalone `.mcaddon` Mode:** Exports Bedrock items (with smart handheld/armor/food component inference), blocks (with light emission inference), entities, block loot tables, and 8 recipe types (shaped, shapeless, smelting, blasting, smoking, campfire, stonecutting, smithing).
- **Direct Modrinth Integration:** Search Fabric mods, resolve URLs/slugs with SHA-512 verification, and import `.mrpack` modpacks.

---

## Step-by-Step Guide: Desktop GUI

1. **Add Your Fabric Mods** (pick any combination):
   - **Add `.jar` / `.mrpack`...** — select one or more local Fabric `.jar` mods or a Modrinth `.mrpack` modpack.
   - **Add Mods Folder...** — load every `.jar` inside your Fabric `mods/` directory.
   - **Add from Modrinth...** — search Modrinth directly (optionally filter by Minecraft version like `1.21.1`) or paste a Modrinth URL/slug (e.g., `https://modrinth.com/mod/fabric-api` or `sodium`) and click **Download**.
2. **Choose Export Mode:**
   - **Geyser + Floodgate (`.mcpack` + Geyser Mappings)** *(Recommended for Fabric servers)* — builds `<PackName>.mcpack`, `geyser_mappings/*.json`, and `conversion_report.md`.
   - **Standalone `.mcaddon`** — builds `<PackName>.mcaddon` containing both a Resource Pack and a Behavior Pack with basic custom items, blocks, and shaped/shapeless crafting recipes.
3. **Run Analysis or Conversion:**
   - Click **Analyze Compatibility** to inspect mods without exporting files.
   - Click **Analyze & Convert** to inspect and generate all Bedrock output files.
4. **Inspect Results:**
   - Click any row in the **Compatibility Matrix** to inspect its **Compatibility Tier**, mixin counts, asset counts, and Bedrock warnings in the **Mod Inspector** tab.
   - Click **Open Output Folder** or **Open Report** when finished.

---

## Installing Output on a Fabric + Geyser + Floodgate Server

1. Make sure your Java server has **Fabric Loader**, **Fabric API**, **Geyser-Fabric**, and **Floodgate-Fabric** installed.
2. Copy the generated **`<PackName>.mcpack`** from your output folder into:
   ```text
   <server>/config/Geyser-Fabric/packs/
   ```
3. Review **`conversion_report.md`** and **`geyser_mappings/<modid>_mappings.json`** in your output folder for any custom items, blocks, or Java-only GUI warnings.
4. Restart your Fabric server. Bedrock players joining via Geyser + Floodgate will automatically download the resource pack.

### Installing Standalone `.mcaddon` (Singleplayer / BDS)
Double-click **`<PackName>.mcaddon`** on Windows/mobile with Minecraft Bedrock installed to import both the Resource Pack and Behavior Pack, then enable both packs (and Holiday/Custom Creator Features if needed) in World Settings.

---

## Compatibility Tiers Explained

| Tier | Meaning |
| :--- | :--- |
| `SERVER_ONLY_COMPATIBLE` | No client assets or client mixins detected; works on Fabric + Geyser without extra client packs. |
| `ASSETS_CONVERTIBLE` | Textures, item/block models, lang, and sounds export cleanly to `.mcpack` for Bedrock players. |
| `PARTIAL_CUSTOM_LOGIC` | Server logic runs on Fabric and static assets export, but custom `Screen` GUIs, custom renderers, entities, or `CustomPayload` packets need manual/plugin bridges (e.g., Cumulus Forms). |
| `CLIENT_ONLY_UNSUPPORTED` | Client-only mod (`environment: client`); Bedrock clients cannot run Java client mods. |

> **Technical Boundary:** Java bytecode, Mixins, custom Java `Screen` GUIs, and OpenGL/Iris/Sodium shaders cannot be transpiled into Bedrock C++/JS. On a Fabric + Geyser + Floodgate server, Java mod logic executes on the Fabric server while Bedrock players receive the converted `.mcpack` assets.

---

## CLI Reference

```powershell
# Analyze local mods, a .mrpack, or a Modrinth URL/slug
python -m fabric_to_bedrock analyze C:\path\to\mods
python -m fabric_to_bedrock analyze https://modrinth.com/mod/fabric-api
python -m fabric_to_bedrock analyze modrinth:fabric-api --mc-version 1.21.1

# Convert local mods to Geyser .mcpack + mappings + report
python -m fabric_to_bedrock convert C:\path\to\mods -o C:\path\to\output -m geyser

# Convert local mods to standalone .mcaddon
python -m fabric_to_bedrock convert C:\path\to\mods -o C:\path\to\output -m mcaddon

# Search, analyze, or convert directly from Modrinth
python -m fabric_to_bedrock modrinth search "sodium" --mc-version 1.21.1
python -m fabric_to_bedrock modrinth analyze fabric-api lithium --mc-version 1.21.1
python -m fabric_to_bedrock modrinth convert fabric-api some-content-mod -o C:\path\to\output -m geyser --mc-version 1.21.1
```

---

## Running Tests
```powershell
python -m unittest discover -s tests -v
```

## License
Licensed under the [MIT License](LICENSE). Contributions and pull requests are welcome!
