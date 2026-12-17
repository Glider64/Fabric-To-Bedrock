"""Generate Geyser/Floodgate mappings, reports, Floodgate bridge templates, and optional .mcaddon."""

from __future__ import annotations

import json
import zipfile
from dataclasses import asdict
from pathlib import Path
from typing import Any

from .asset_converter import (
    BedrockPackBuildStats,
    _collect_archive_files,
    build_bedrock_resource_pack,
    deterministic_uuid,
)
from .jar_inspector import analyze_fabric_jar
from .models import ConversionMode, ConversionResult, ModAnalysis

_FURNACE_TAGS: dict[str, str] = {
    "smelting": "furnace",
    "blasting": "blast_furnace",
    "smoking": "smoker",
    "campfire_cooking": "campfire",
    "stonecutting": "stonecutter",
}


def _item_display_name(mod_id: str, item_name: str, lang_lookup: dict[str, str]) -> str:
    key = f"item.{mod_id}.{item_name}"
    if key in lang_lookup:
        return lang_lookup[key]
    return item_name.replace("_", " ").title()


def _load_mod_en_lang(analysis: ModAnalysis) -> dict[str, str]:
    en_files = [p for p in analysis.lang_files if p.lower().endswith("/en_us.json")]
    if not en_files:
        return {}
    file_map = _collect_archive_files(analysis)
    raw_bytes = file_map.get(en_files[0])
    if not raw_bytes:
        return {}
    try:
        raw = json.loads(raw_bytes.decode("utf-8", errors="replace"))
    except json.JSONDecodeError:
        return {}
    return {k: v for k, v in raw.items() if isinstance(v, str)} if isinstance(raw, dict) else {}


def _extract_ingredient_item(ing: Any) -> str | None:
    if isinstance(ing, str):
        return ing
    if isinstance(ing, list) and ing:
        return _extract_ingredient_item(ing[0])
    if isinstance(ing, dict):
        return ing.get("item") or ing.get("tag")
    return None


def _convert_java_recipe_to_bedrock(
    mod_id: str,
    recipe_name: str,
    raw_recipe: dict[str, Any],
) -> dict[str, Any] | None:
    rtype = str(raw_recipe.get("type", "")).removeprefix("minecraft:")
    identifier = f"{mod_id}:{recipe_name}"

    result_obj = raw_recipe.get("result")
    if isinstance(result_obj, str):
        result_item = result_obj
        count = int(raw_recipe.get("count", 1))
    elif isinstance(result_obj, dict):
        result_item = result_obj.get("id") or result_obj.get("item")
        count = int(result_obj.get("count", 1))
    else:
        return None
    if not isinstance(result_item, str):
        return None

    if rtype == "crafting_shaped":
        pattern = raw_recipe.get("pattern")
        raw_key = raw_recipe.get("key")
        if not isinstance(pattern, list) or not isinstance(raw_key, dict):
            return None
        bedrock_key: dict[str, dict[str, str]] = {}
        for symbol, ing in raw_key.items():
            item_id = _extract_ingredient_item(ing)
            if isinstance(item_id, str):
                bedrock_key[symbol] = {"item": item_id}
        if not bedrock_key:
            return None
        return {
            "format_version": "1.20.10",
            "minecraft:recipe_shaped": {
                "description": {"identifier": identifier},
                "tags": ["crafting_table"],
                "pattern": pattern,
                "key": bedrock_key,
                "result": {"item": result_item, "count": count},
            },
        }

    if rtype == "crafting_shapeless":
        raw_ings = raw_recipe.get("ingredients")
        if not isinstance(raw_ings, list):
            return None
        bedrock_ings: list[dict[str, str]] = []
        for ing in raw_ings:
            item_id = _extract_ingredient_item(ing)
            if isinstance(item_id, str):
                bedrock_ings.append({"item": item_id})
        if not bedrock_ings:
            return None
        return {
            "format_version": "1.20.10",
            "minecraft:recipe_shapeless": {
                "description": {"identifier": identifier},
                "tags": ["crafting_table"],
                "ingredients": bedrock_ings,
                "result": {"item": result_item, "count": count},
            },
        }

    if rtype in _FURNACE_TAGS:
        inp = _extract_ingredient_item(raw_recipe.get("ingredient"))
        if not isinstance(inp, str):
            return None
        return {
            "format_version": "1.20.10",
            "minecraft:recipe_furnace": {
                "description": {"identifier": identifier},
                "tags": [_FURNACE_TAGS[rtype]],
                "input": inp,
                "output": result_item,
            },
        }

    if rtype == "smithing_transform":
        template = _extract_ingredient_item(raw_recipe.get("template"))
        base = _extract_ingredient_item(raw_recipe.get("base"))
        addition = _extract_ingredient_item(raw_recipe.get("addition"))
        if not (isinstance(template, str) and isinstance(base, str) and isinstance(addition, str)):
            return None
        return {
            "format_version": "1.20.10",
            "minecraft:recipe_smithing_transform": {
                "description": {"identifier": identifier},
                "tags": ["smithing_table"],
                "template": template,
                "base": base,
                "addition": addition,
                "result": result_item,
            },
        }

    return None


def _convert_java_loot_table_to_bedrock(raw_lt: dict[str, Any]) -> dict[str, Any] | None:
    pools_in = raw_lt.get("pools")
    if not isinstance(pools_in, list) or not pools_in:
        return None

    pools_out: list[dict[str, Any]] = []
    for pool in pools_in:
        if not isinstance(pool, dict):
            continue
        entries_out: list[dict[str, Any]] = []
        for entry in pool.get("entries", []) or []:
            if not isinstance(entry, dict):
                continue
            etype = str(entry.get("type", "")).removeprefix("minecraft:")
            if etype == "item" and isinstance(entry.get("name"), str):
                entries_out.append(
                    {
                        "type": "item",
                        "name": entry["name"],
                        "weight": int(entry.get("weight", 1)),
                    }
                )
            elif etype == "alternatives" and isinstance(entry.get("children"), list):
                for child in entry["children"]:
                    if isinstance(child, dict) and isinstance(child.get("name"), str):
                        entries_out.append(
                            {
                                "type": "item",
                                "name": child["name"],
                                "weight": int(child.get("weight", 1)),
                            }
                        )
        if entries_out:
            rolls = pool.get("rolls", 1)
            pools_out.append(
                {
                    "rolls": int(rolls) if isinstance(rolls, (int, float)) else 1,
                    "entries": entries_out,
                }
            )

    return {"pools": pools_out} if pools_out else None


def _infer_bedrock_item_components(
    item_name: str,
    mod_id: str,
    is_handheld: bool,
) -> dict[str, Any]:
    """Infer helpful Bedrock item components from item name and handheld parent."""
    low = item_name.lower()
    components: dict[str, Any] = {
        "minecraft:icon": {"texture": f"{mod_id}_{item_name}"},
        "minecraft:max_stack_size": 64,
    }
    if is_handheld or any(t in low for t in ("sword", "pickaxe", "axe", "shovel", "hoe", "wand", "staff")):
        components["minecraft:hand_equipped"] = True
        components["minecraft:max_stack_size"] = 1

    armor_slots = {
        "helmet": "slot.armor.head",
        "chestplate": "slot.armor.chest",
        "leggings": "slot.armor.legs",
        "boots": "slot.armor.feet",
    }
    for suffix, slot in armor_slots.items():
        if suffix in low:
            components["minecraft:max_stack_size"] = 1
            components["minecraft:wearable"] = {"slot": slot, "protection": 3}
            break

    if any(f in low for f in ("apple", "bread", "berry", "berries", "meat", "steak", "stew", "pie", "cookie", "cheese")):
        components["minecraft:food"] = {"nutrition": 4, "saturation_modifier": 0.6}
        components["minecraft:use_animation"] = "eat"

    return components


def _infer_bedrock_block_components(block_name: str) -> dict[str, Any]:
    low = block_name.lower()
    components: dict[str, Any] = {
        "minecraft:destructible_by_mining": {"seconds_to_destroy": 1.5},
    }
    if any(g in low for g in ("lamp", "lantern", "torch", "glow", "crystal", "beacon")):
        components["minecraft:light_emission"] = 12
    return components


def _write_geyser_mappings(
    analyses: list[ModAnalysis],
    rp_stats: BedrockPackBuildStats,
    output_dir: Path,
) -> tuple[Path, int, int]:
    mappings_dir = output_dir / "geyser_mappings"
    mappings_dir.mkdir(parents=True, exist_ok=True)

    total_items = 0
    total_blocks = 0
    v2_entries: list[dict[str, Any]] = []
    cmd_counter = 1000

    for analysis in analyses:
        mod_id = analysis.metadata.mod_id
        lang_lookup = _load_mod_en_lang(analysis)

        custom_items: list[dict[str, Any]] = []
        for model_entry in analysis.item_models:
            item_name = Path(model_entry).stem
            item_id = f"{mod_id}:{item_name}"
            tex_key = f"{mod_id}_{item_name}"
            display_name = _item_display_name(mod_id, item_name, lang_lookup)
            is_hh = item_id in rp_stats.handheld_items or any(
                t in item_name.lower() for t in ("sword", "pickaxe", "axe", "shovel", "hoe")
            )
            custom_items.append(
                {
                    "java_identifier": item_id,
                    "bedrock_identifier": item_id,
                    "display_name": display_name,
                    "icon": tex_key,
                    "texture_path": rp_stats.item_textures.get(item_id, ""),
                    "display_type": "handheld" if is_hh else "default",
                    "suggested_custom_model_data": cmd_counter,
                    "allow_offhand": True,
                }
            )
            v2_entries.append(
                {
                    "name": f"{mod_id}_{item_name}",
                    "allow_offhand": True,
                    "display_name": display_name,
                    "icon": tex_key,
                    "custom_model_data": cmd_counter,
                    "display_type": "handheld" if is_hh else "default",
                }
            )
            cmd_counter += 1

        custom_blocks: list[dict[str, Any]] = []
        for block_key in sorted(rp_stats.block_definitions.keys()):
            if not block_key.startswith(f"{mod_id}:"):
                continue
            block_name = block_key.split(":", 1)[1]
            custom_blocks.append(
                {
                    "java_identifier": block_key,
                    "bedrock_identifier": block_key,
                    "display_name": lang_lookup.get(
                        f"block.{mod_id}.{block_name}", block_name.replace("_", " ").title()
                    ),
                    "texture_path": rp_stats.terrain_textures.get(block_key, ""),
                    "geometry_identifier": f"geometry.{mod_id}.{block_name}",
                }
            )

        mod_entities = [
            {
                "java_identifier": eid,
                "bedrock_identifier": eid,
                "display_name": lang_lookup.get(
                    f"entity.{mod_id}.{eid.split(':', 1)[1]}",
                    eid.split(":", 1)[1].replace("_", " ").title(),
                ),
                "client_entity_file": f"entity/{mod_id}_{eid.split(':', 1)[1]}.entity.json",
            }
            for eid in rp_stats.entity_ids
            if eid.startswith(f"{mod_id}:")
        ]

        total_items += len(custom_items)
        total_blocks += len(custom_blocks)

        payload = {
            "mod_id": mod_id,
            "mod_name": analysis.metadata.name,
            "mod_version": analysis.metadata.version,
            "compatibility_tier": analysis.findings.tier.value,
            "items": custom_items,
            "blocks": custom_blocks,
            "entities": mod_entities,
        }
        (mappings_dir / f"{mod_id}_mappings.json").write_text(
            json.dumps(payload, indent=2),
            encoding="utf-8",
        )

    if v2_entries:
        v2_payload = {
            "format_version": 2,
            "items": {
                "minecraft:paper": v2_entries,
            },
        }
        (mappings_dir / "geyser_custom_items_v2.json").write_text(
            json.dumps(v2_payload, indent=2),
            encoding="utf-8",
        )

    return mappings_dir, total_items, total_blocks


def _write_server_checklist(analyses: list[ModAnalysis], output_dir: Path) -> Path:
    """Create an actionable server deployment checklist categorizing every inspected mod."""
    server_safe = [a for a in analyses if a.findings.tier.value == "SERVER_ONLY_COMPATIBLE"]
    assets_ok = [a for a in analyses if a.findings.tier.value == "ASSETS_CONVERTIBLE"]
    partial = [a for a in analyses if a.findings.tier.value == "PARTIAL_CUSTOM_LOGIC"]
    client_only = [a for a in analyses if a.findings.tier.value == "CLIENT_ONLY_UNSUPPORTED"]

    lines = [
        "# Fabric + Geyser + Floodgate Server Deployment Checklist",
        "",
        "## 1. Keep on Fabric Server (Works Out-of-the-Box for Bedrock)",
    ]
    lines.extend(
        [f"- `{a.metadata.name}` (`{a.metadata.mod_id}` v{a.metadata.version})" for a in server_safe]
        or ["- *(None)*"]
    )

    lines.extend(["", "## 2. Keep on Fabric Server + Install Generated `.mcpack` in Geyser"])
    lines.extend(
        [f"- `{a.metadata.name}` (`{a.metadata.mod_id}` v{a.metadata.version})" for a in assets_ok]
        or ["- *(None)*"]
    )

    lines.extend(["", "## 3. Partial Compatibility (Server Runs; Check Warnings / Bridge Template)"])
    if partial:
        for a in partial:
            lines.append(f"- `{a.metadata.name}` (`{a.metadata.mod_id}` v{a.metadata.version})")
            for rec in a.findings.recommendations:
                lines.append(f"  - Fix: {rec}")
    else:
        lines.append("- *(None)*")

    lines.extend(["", "## 4. Do NOT Install on Dedicated Server (Java Client-Only Mods)"])
    lines.extend(
        [
            f"- `{a.metadata.name}` (`{a.metadata.mod_id}` v{a.metadata.version}) — keep on Java clients only"
            for a in client_only
        ]
        or ["- *(None)*"]
    )

    lines.extend(
        [
            "",
            "## 5. Recommended Geyser `config.yml` Settings",
            "```yaml",
            "add-non-bedrock-items: true",
            "allow-custom-skulls: true",
            "above-bedrock-nether-building: false",
            "```",
            "",
        ]
    )

    checklist_path = output_dir / "server_deployment_checklist.md"
    checklist_path.write_text("\n".join(lines), encoding="utf-8")
    return checklist_path


def _write_floodgate_bridge_template(
    analyses: list[ModAnalysis],
    output_dir: Path,
) -> Path | None:
    """Generate a Floodgate + Cumulus Form companion template for mods with custom GUIs/networking."""
    needing_bridge = [
        a for a in analyses if a.findings.has_custom_screens or a.findings.has_custom_networking
    ]
    if not needing_bridge:
        return None

    bridge_dir = output_dir / "bedrock_bridge_template"
    bridge_dir.mkdir(parents=True, exist_ok=True)

    mod_ids = [a.metadata.mod_id for a in needing_bridge]
    java_src = f'''package com.example.bedrockbridge;

import org.geysermc.cumulus.form.SimpleForm;
import org.geysermc.floodgate.api.FloodgateApi;
import java.util.UUID;

/**
 * Starter Floodgate + Cumulus Form bridge generated by Fabric-to-Bedrock Studio.
 * Detected mods needing GUI/packet bridges: {", ".join(mod_ids)}
 */
public final class BedrockCompatBridge {{
    private BedrockCompatBridge() {{}}

    public static boolean isBedrockPlayer(UUID playerUuid) {{
        return FloodgateApi.getInstance().isFloodgatePlayer(playerUuid);
    }}

    public static void sendModMenuForm(UUID playerUuid, String title, Runnable onPrimaryAction) {{
        if (!isBedrockPlayer(playerUuid)) {{
            return;
        }}
        SimpleForm form = SimpleForm.builder()
            .title(title)
            .content("Bedrock compatibility menu (replaces Java Screen GUI).")
            .button("Open Action")
            .validResultHandler(response -> {{
                if (response.clickedButtonId() == 0 && onPrimaryAction != null) {{
                    onPrimaryAction.run();
                }}
            }})
            .build();
        FloodgateApi.getInstance().sendForm(playerUuid, form);
    }}
}}
'''
    (bridge_dir / "BedrockCompatBridge.java").write_text(java_src, encoding="utf-8")

    readme_txt = (
        "# Floodgate + Cumulus Companion Bridge Template\n\n"
        "The following analyzed mods use Java `Screen` GUIs or custom `CustomPayload` networking:\n"
        + "\n".join(f"- `{a.metadata.name}` (`{a.metadata.mod_id}`)" for a in needing_bridge)
        + "\n\nUse `BedrockCompatBridge.java` inside a small server-side Fabric companion mod (with Floodgate API + Cumulus) "
        "to present native Bedrock Forms instead of Java Screens when `isBedrockPlayer(uuid)` is true.\n"
    )
    (bridge_dir / "README_BRIDGE.md").write_text(readme_txt, encoding="utf-8")
    return bridge_dir


def _build_standalone_mcaddon(
    analyses: list[ModAnalysis],
    rp_stats: BedrockPackBuildStats,
    output_dir: Path,
    pack_name: str,
) -> tuple[Path, int, int]:
    bp_dir = output_dir / "behavior_pack"
    bp_dir.mkdir(parents=True, exist_ok=True)

    bp_header_uuid = deterministic_uuid(f"{pack_name}:bp_header")
    bp_module_uuid = deterministic_uuid(f"{pack_name}:bp_module")
    recipes_converted = 0
    loot_tables_converted = 0

    bp_manifest = {
        "format_version": 2,
        "header": {
            "name": f"{pack_name} Behavior",
            "description": "Extracted items, blocks, entities, loot tables, and recipes (no Java code translated)",
            "uuid": bp_header_uuid,
            "version": [1, 0, 0],
            "min_engine_version": [1, 20, 0],
        },
        "modules": [
            {
                "description": "Data module",
                "type": "data",
                "uuid": bp_module_uuid,
                "version": [1, 0, 0],
            }
        ],
        "dependencies": [
            {
                "uuid": rp_stats.header_uuid,
                "version": rp_stats.header_version,
            }
        ],
    }
    (bp_dir / "manifest.json").write_text(json.dumps(bp_manifest, indent=2), encoding="utf-8")

    for analysis in analyses:
        mod_id = analysis.metadata.mod_id
        file_map = _collect_archive_files(analysis)

        for model_entry in analysis.item_models:
            item_name = Path(model_entry).stem
            item_id = f"{mod_id}:{item_name}"
            components = _infer_bedrock_item_components(
                item_name=item_name,
                mod_id=mod_id,
                is_handheld=item_id in rp_stats.handheld_items,
            )
            item_def = {
                "format_version": "1.20.50",
                "minecraft:item": {
                    "description": {"identifier": item_id},
                    "components": components,
                },
            }
            item_path = bp_dir / "items" / f"{mod_id}_{item_name}.json"
            item_path.parent.mkdir(parents=True, exist_ok=True)
            item_path.write_text(json.dumps(item_def, indent=2), encoding="utf-8")

        for block_key in sorted(rp_stats.block_definitions.keys()):
            if not block_key.startswith(f"{mod_id}:"):
                continue
            block_name = block_key.split(":", 1)[1]
            block_def = {
                "format_version": "1.20.50",
                "minecraft:block": {
                    "description": {"identifier": block_key},
                    "components": _infer_bedrock_block_components(block_name),
                },
            }
            block_path = bp_dir / "blocks" / f"{mod_id}_{block_name}.json"
            block_path.parent.mkdir(parents=True, exist_ok=True)
            block_path.write_text(json.dumps(block_def, indent=2), encoding="utf-8")

        for eid in rp_stats.entity_ids:
            if not eid.startswith(f"{mod_id}:"):
                continue
            ename = eid.split(":", 1)[1]
            ent_def = {
                "format_version": "1.20.50",
                "minecraft:entity": {
                    "description": {"identifier": eid, "is_spawnable": True, "is_summonable": True},
                    "components": {
                        "minecraft:type_family": {"family": [mod_id, "mob"]},
                        "minecraft:health": {"value": 20, "max": 20},
                        "minecraft:physics": {},
                    },
                },
            }
            ent_path = bp_dir / "entities" / f"{mod_id}_{ename}.json"
            ent_path.parent.mkdir(parents=True, exist_ok=True)
            ent_path.write_text(json.dumps(ent_def, indent=2), encoding="utf-8")

        for rec_entry in analysis.recipe_files:
            raw_bytes = file_map.get(rec_entry)
            if not raw_bytes:
                continue
            try:
                raw_rec = json.loads(raw_bytes.decode("utf-8", errors="replace"))
            except json.JSONDecodeError:
                continue
            if not isinstance(raw_rec, dict):
                continue
            rec_name = Path(rec_entry).stem
            converted = _convert_java_recipe_to_bedrock(mod_id, rec_name, raw_rec)
            if converted:
                rec_path = bp_dir / "recipes" / f"{mod_id}_{rec_name}.json"
                rec_path.parent.mkdir(parents=True, exist_ok=True)
                rec_path.write_text(json.dumps(converted, indent=2), encoding="utf-8")
                recipes_converted += 1

        for lt_entry in analysis.loot_table_files:
            raw_bytes = file_map.get(lt_entry)
            if not raw_bytes:
                continue
            try:
                raw_lt = json.loads(raw_bytes.decode("utf-8", errors="replace"))
            except json.JSONDecodeError:
                continue
            if not isinstance(raw_lt, dict):
                continue
            converted_lt = _convert_java_loot_table_to_bedrock(raw_lt)
            if converted_lt:
                lt_name = Path(lt_entry).stem
                lt_path = bp_dir / "loot_tables" / "blocks" / f"{mod_id}_{lt_name}.json"
                lt_path.parent.mkdir(parents=True, exist_ok=True)
                lt_path.write_text(json.dumps(converted_lt, indent=2), encoding="utf-8")
                loot_tables_converted += 1

    mcaddon_path = output_dir / f"{pack_name}.mcaddon"
    with zipfile.ZipFile(mcaddon_path, "w", compression=zipfile.ZIP_DEFLATED) as out_zip:
        for folder_name, folder_path in (
            ("resource_pack", rp_stats.rp_dir),
            ("behavior_pack", bp_dir),
        ):
            for file_path in sorted(folder_path.rglob("*")):
                if file_path.is_file():
                    arc = f"{folder_name}/{file_path.relative_to(folder_path).as_posix()}"
                    out_zip.write(file_path, arcname=arc)

    return mcaddon_path, recipes_converted, loot_tables_converted


def _write_reports(
    result: ConversionResult,
    mode: ConversionMode,
) -> tuple[Path, Path]:
    md_path = result.output_dir / "conversion_report.md"
    json_path = result.output_dir / "conversion_report.json"

    lines: list[str] = [
        "# Fabric-to-Bedrock Conversion & Compatibility Report",
        "",
        f"- **Mode:** `{mode.value}`",
        f"- **Mods analyzed:** {len(result.analyses)}",
        f"- **Converted textures:** {result.converted_textures}",
        f"- **Flipbook animations:** {result.converted_animations}",
        f"- **Mapped items:** {result.converted_items}",
        f"- **Mapped blocks:** {result.converted_blocks}",
        f"- **Block geometries generated:** {result.converted_geometries}",
        f"- **Entity stubs generated:** {result.converted_entities}",
        f"- **Sounds copied:** {result.converted_sounds}",
        f"- **Recipes converted:** {result.converted_recipes}",
        f"- **Loot tables converted:** {result.converted_loot_tables}",
        "",
        "## Output Files",
    ]
    if result.mcpack_path:
        lines.append(f"- Bedrock Resource Pack (for Geyser `packs/`): `{result.mcpack_path.name}`")
    if result.mcaddon_path:
        lines.append(
            f"- Standalone Bedrock Addon (assets + items/blocks/entities/recipes/loot): `{result.mcaddon_path.name}`"
        )
    if result.geyser_mappings_dir:
        lines.append(f"- Geyser mappings directory: `{result.geyser_mappings_dir.name}/`")
    if result.bridge_dir:
        lines.append(f"- Floodgate/Cumulus bridge starter template: `{result.bridge_dir.name}/`")

    lines.extend(["", "## Per-Mod Compatibility Breakdown", ""])

    json_mods: list[dict[str, Any]] = []
    for a in result.analyses:
        f = a.findings
        lines.append(f"### {a.metadata.name} (`{a.metadata.mod_id}` v{a.metadata.version})")
        lines.append(f"- **Compatibility Tier:** `{f.tier.value}`")
        lines.append(f"- **Environment:** `{a.metadata.environment}` | **Classes:** {a.class_count}")
        lines.append(
            f"- **Mixins:** {f.client_mixins} client, {f.common_mixins} common, {f.server_mixins} server"
        )
        lines.append(
            f"- **Assets found:** {len(a.textures)} textures ({len(a.mcmeta_files)} animated), "
            f"{len(a.item_models)} items, {len(a.block_models)} block models, {len(a.blockstates)} blockstates, "
            f"{len(a.sound_files)} sounds, {len(a.recipe_files)} recipes, {len(a.loot_table_files)} loot tables"
        )
        if f.notes:
            lines.append("- **Notes:**")
            for n in f.notes:
                lines.append(f"  - {n}")
        if f.warnings:
            lines.append("- **Bedrock Compatibility Warnings:**")
            for w in f.warnings:
                lines.append(f"  - {w}")
        if f.recommendations:
            lines.append("- **Recommended Fixes / Bridges:**")
            for rec in f.recommendations:
                lines.append(f"  - {rec}")
        lines.append("")

        json_mods.append(
            {
                "jar_file": a.jar_path.name,
                "metadata": asdict(a.metadata),
                "findings": asdict(a.findings),
                "asset_counts": {
                    "textures": len(a.textures),
                    "mcmeta_animations": len(a.mcmeta_files),
                    "item_models": len(a.item_models),
                    "block_models": len(a.block_models),
                    "blockstates": len(a.blockstates),
                    "lang_files": len(a.lang_files),
                    "sound_files": len(a.sound_files),
                    "recipe_files": len(a.recipe_files),
                    "loot_table_files": len(a.loot_table_files),
                },
            }
        )

    lines.extend(
        [
            "## Important Setup & Scope Notes",
            "- On a **Fabric + Geyser + Floodgate** server, drop the generated `.mcpack` into `config/Geyser-Fabric/packs/`.",
            "- Java bytecode, Mixins, custom `Screen` GUIs, and custom shaders/entity renderers are **not** transpiled into Bedrock C++/JS; server-side mod logic runs on Fabric while Bedrock players receive the converted resource pack assets.",
            "",
        ]
    )

    md_path.write_text("\n".join(lines), encoding="utf-8")
    json_path.write_text(
        json.dumps(
            {
                "mode": mode.value,
                "summary": {
                    "mods_analyzed": len(result.analyses),
                    "converted_textures": result.converted_textures,
                    "converted_animations": result.converted_animations,
                    "converted_items": result.converted_items,
                    "converted_blocks": result.converted_blocks,
                    "converted_geometries": result.converted_geometries,
                    "converted_entities": result.converted_entities,
                    "converted_sounds": result.converted_sounds,
                    "converted_recipes": result.converted_recipes,
                    "converted_loot_tables": result.converted_loot_tables,
                },
                "mods": json_mods,
            },
            indent=2,
            default=str,
        ),
        encoding="utf-8",
    )
    return md_path, json_path


def convert_fabric_mods(
    jar_paths: list[Path],
    output_dir: Path,
    mode: ConversionMode = ConversionMode.GEYSER_PACK,
    pack_name: str = "FabricToBedrockPack",
) -> ConversionResult:
    """Analyze Fabric .jar files and build Bedrock packs, Geyser mappings, bridges, and reports."""
    if not jar_paths:
        raise ValueError("At least one Fabric .jar file must be provided.")

    output_dir = Path(output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)

    analyses: list[ModAnalysis] = []
    logs: list[str] = []
    for jp in jar_paths:
        analysis = analyze_fabric_jar(jp)
        analyses.append(analysis)
        logs.append(
            f"Analyzed {jp.name} -> {analysis.metadata.mod_id} ({analysis.findings.tier.value})"
        )

    rp_stats = build_bedrock_resource_pack(
        analyses=analyses,
        output_dir=output_dir,
        pack_name=pack_name,
    )
    logs.extend(rp_stats.logs)

    mappings_dir, mapped_items, mapped_blocks = _write_geyser_mappings(
        analyses=analyses,
        rp_stats=rp_stats,
        output_dir=output_dir,
    )

    bridge_dir = _write_floodgate_bridge_template(analyses=analyses, output_dir=output_dir)
    if bridge_dir:
        logs.append(f"Generated Floodgate/Cumulus bridge starter template in {bridge_dir.name}/")

    checklist_path = _write_server_checklist(analyses=analyses, output_dir=output_dir)
    logs.append(f"Generated {checklist_path.name}")

    mcaddon_path: Path | None = None
    recipes_converted = 0
    loot_tables_converted = 0
    if mode == ConversionMode.STANDALONE_MCADDON:
        mcaddon_path, recipes_converted, loot_tables_converted = _build_standalone_mcaddon(
            analyses=analyses,
            rp_stats=rp_stats,
            output_dir=output_dir,
            pack_name=pack_name,
        )
        logs.append(
            f"Built standalone .mcaddon ({mcaddon_path.name}) with {recipes_converted} recipe(s) "
            f"and {loot_tables_converted} loot table(s)."
        )

    result = ConversionResult(
        output_dir=output_dir,
        mcpack_path=rp_stats.mcpack_path,
        mcaddon_path=mcaddon_path,
        geyser_mappings_dir=mappings_dir,
        bridge_dir=bridge_dir,
        converted_items=mapped_items,
        converted_blocks=mapped_blocks,
        converted_textures=rp_stats.textures_written,
        converted_animations=rp_stats.animations_written,
        converted_geometries=rp_stats.geometries_written,
        converted_entities=rp_stats.entities_written,
        converted_sounds=rp_stats.sounds_written,
        converted_recipes=recipes_converted,
        converted_loot_tables=loot_tables_converted,
        analyses=analyses,
        logs=logs,
    )
    md_path, json_path = _write_reports(result, mode)
    result.report_markdown_path = md_path
    result.report_json_path = json_path
    return result
