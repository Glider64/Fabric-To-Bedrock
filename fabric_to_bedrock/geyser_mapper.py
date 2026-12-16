"""Generate Geyser/Floodgate mappings, compatibility reports, and optional standalone .mcaddon."""

from __future__ import annotations

import json
import zipfile
from dataclasses import asdict
from pathlib import Path
from typing import Any

from .asset_converter import (
    BedrockPackBuildStats,
    build_bedrock_resource_pack,
    deterministic_uuid,
)
from .jar_inspector import analyze_fabric_jar
from .models import ConversionMode, ConversionResult, ModAnalysis


def _item_display_name(mod_id: str, item_name: str, lang_lookup: dict[str, str]) -> str:
    key = f"item.{mod_id}.{item_name}"
    if key in lang_lookup:
        return lang_lookup[key]
    return item_name.replace("_", " ").title()


def _load_mod_en_lang(analysis: ModAnalysis) -> dict[str, str]:
    en_files = [p for p in analysis.lang_files if p.lower().endswith("/en_us.json")]
    if not en_files:
        return {}
    with zipfile.ZipFile(analysis.jar_path, "r") as zf:
        try:
            raw = json.loads(zf.read(en_files[0]).decode("utf-8", errors="replace"))
        except json.JSONDecodeError:
            return {}
    return {k: v for k, v in raw.items() if isinstance(v, str)} if isinstance(raw, dict) else {}


def _write_geyser_mappings(
    analyses: list[ModAnalysis],
    rp_stats: BedrockPackBuildStats,
    output_dir: Path,
) -> tuple[Path, int, int]:
    mappings_dir = output_dir / "geyser_mappings"
    mappings_dir.mkdir(parents=True, exist_ok=True)

    total_items = 0
    total_blocks = 0

    for analysis in analyses:
        mod_id = analysis.metadata.mod_id
        lang_lookup = _load_mod_en_lang(analysis)

        custom_items: list[dict[str, Any]] = []
        for idx, model_entry in enumerate(analysis.item_models, start=1000):
            item_name = Path(model_entry).stem
            tex_key = f"{mod_id}_{item_name}"
            custom_items.append(
                {
                    "java_identifier": f"{mod_id}:{item_name}",
                    "bedrock_identifier": f"{mod_id}:{item_name}",
                    "display_name": _item_display_name(mod_id, item_name, lang_lookup),
                    "icon": tex_key,
                    "texture_path": rp_stats.item_textures.get(f"{mod_id}:{item_name}", ""),
                    "suggested_custom_model_data": idx,
                    "allow_offhand": True,
                }
            )

        custom_blocks: list[dict[str, Any]] = []
        for model_entry in analysis.block_models:
            block_name = Path(model_entry).stem
            block_key = f"{mod_id}:{block_name}"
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

        total_items += len(custom_items)
        total_blocks += len(custom_blocks)

        payload = {
            "mod_id": mod_id,
            "mod_name": analysis.metadata.name,
            "mod_version": analysis.metadata.version,
            "compatibility_tier": analysis.findings.tier.value,
            "items": custom_items,
            "blocks": custom_blocks,
        }
        (mappings_dir / f"{mod_id}_mappings.json").write_text(
            json.dumps(payload, indent=2),
            encoding="utf-8",
        )

    return mappings_dir, total_items, total_blocks


def _convert_java_recipe_to_bedrock(
    mod_id: str,
    recipe_name: str,
    raw_recipe: dict[str, Any],
) -> dict[str, Any] | None:
    rtype = str(raw_recipe.get("type", "")).removeprefix("minecraft:")
    result = raw_recipe.get("result")
    if not isinstance(result, dict):
        return None
    result_item = result.get("id") or result.get("item")
    if not isinstance(result_item, str):
        return None
    count = int(result.get("count", 1))
    identifier = f"{mod_id}:{recipe_name}"

    if rtype == "crafting_shaped":
        pattern = raw_recipe.get("pattern")
        raw_key = raw_recipe.get("key")
        if not isinstance(pattern, list) or not isinstance(raw_key, dict):
            return None
        bedrock_key: dict[str, dict[str, str]] = {}
        for symbol, ing in raw_key.items():
            if isinstance(ing, str):
                bedrock_key[symbol] = {"item": ing}
            elif isinstance(ing, dict):
                item_id = ing.get("item") or ing.get("tag")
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
            if isinstance(ing, str):
                bedrock_ings.append({"item": ing})
            elif isinstance(ing, dict):
                item_id = ing.get("item") or ing.get("tag")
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

    return None


def _build_standalone_mcaddon(
    analyses: list[ModAnalysis],
    rp_stats: BedrockPackBuildStats,
    output_dir: Path,
    pack_name: str,
) -> tuple[Path, int]:
    bp_dir = output_dir / "behavior_pack"
    bp_dir.mkdir(parents=True, exist_ok=True)

    bp_header_uuid = deterministic_uuid(f"{pack_name}:bp_header")
    bp_module_uuid = deterministic_uuid(f"{pack_name}:bp_module")
    recipes_converted = 0

    bp_manifest = {
        "format_version": 2,
        "header": {
            "name": f"{pack_name} Behavior",
            "description": "Extracted items, blocks, and crafting recipes (no Java code translated)",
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
        for model_entry in analysis.item_models:
            item_name = Path(model_entry).stem
            item_def = {
                "format_version": "1.20.50",
                "minecraft:item": {
                    "description": {
                        "identifier": f"{mod_id}:{item_name}",
                    },
                    "components": {
                        "minecraft:icon": {"texture": f"{mod_id}_{item_name}"},
                        "minecraft:max_stack_size": 64,
                    },
                },
            }
            item_path = bp_dir / "items" / f"{mod_id}_{item_name}.json"
            item_path.parent.mkdir(parents=True, exist_ok=True)
            item_path.write_text(json.dumps(item_def, indent=2), encoding="utf-8")

        for model_entry in analysis.block_models:
            block_name = Path(model_entry).stem
            block_def = {
                "format_version": "1.20.50",
                "minecraft:block": {
                    "description": {
                        "identifier": f"{mod_id}:{block_name}",
                    },
                    "components": {
                        "minecraft:destructible_by_mining": {"seconds_to_destroy": 1.5},
                    },
                },
            }
            block_path = bp_dir / "blocks" / f"{mod_id}_{block_name}.json"
            block_path.parent.mkdir(parents=True, exist_ok=True)
            block_path.write_text(json.dumps(block_def, indent=2), encoding="utf-8")

        if analysis.recipe_files:
            with zipfile.ZipFile(analysis.jar_path, "r") as zf:
                for rec_entry in analysis.recipe_files:
                    try:
                        raw_rec = json.loads(zf.read(rec_entry).decode("utf-8", errors="replace"))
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

    return mcaddon_path, recipes_converted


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
        f"- **Mapped items:** {result.converted_items}",
        f"- **Mapped blocks:** {result.converted_blocks}",
        f"- **Block geometries generated:** {result.converted_geometries}",
        f"- **Sounds copied:** {result.converted_sounds}",
        f"- **Recipes converted:** {result.converted_recipes}",
        "",
        "## Output Files",
    ]
    if result.mcpack_path:
        lines.append(f"- Bedrock Resource Pack (for Geyser `packs/`): `{result.mcpack_path.name}`")
    if result.mcaddon_path:
        lines.append(
            f"- Standalone Bedrock Addon (assets + basic items/blocks/recipes only): `{result.mcaddon_path.name}`"
        )
    if result.geyser_mappings_dir:
        lines.append(f"- Geyser mappings directory: `{result.geyser_mappings_dir.name}/`")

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
            f"- **Assets found:** {len(a.textures)} textures, {len(a.item_models)} item models, "
            f"{len(a.block_models)} block models, {len(a.sound_files)} sounds, {len(a.recipe_files)} recipes"
        )
        if f.notes:
            lines.append("- **Notes:**")
            for n in f.notes:
                lines.append(f"  - {n}")
        if f.warnings:
            lines.append("- **Bedrock Compatibility Warnings:**")
            for w in f.warnings:
                lines.append(f"  - {w}")
        lines.append("")

        json_mods.append(
            {
                "jar_file": a.jar_path.name,
                "metadata": asdict(a.metadata),
                "findings": asdict(a.findings),
                "asset_counts": {
                    "textures": len(a.textures),
                    "item_models": len(a.item_models),
                    "block_models": len(a.block_models),
                    "lang_files": len(a.lang_files),
                    "sound_files": len(a.sound_files),
                    "recipe_files": len(a.recipe_files),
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
                    "converted_items": result.converted_items,
                    "converted_blocks": result.converted_blocks,
                    "converted_geometries": result.converted_geometries,
                    "converted_sounds": result.converted_sounds,
                    "converted_recipes": result.converted_recipes,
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
    """Analyze Fabric .jar files and build Bedrock packs, Geyser mappings, and reports."""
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

    mcaddon_path: Path | None = None
    recipes_converted = 0
    if mode == ConversionMode.STANDALONE_MCADDON:
        mcaddon_path, recipes_converted = _build_standalone_mcaddon(
            analyses=analyses,
            rp_stats=rp_stats,
            output_dir=output_dir,
            pack_name=pack_name,
        )
        logs.append(
            f"Built standalone .mcaddon ({mcaddon_path.name}) with {recipes_converted} recipe(s)."
        )

    result = ConversionResult(
        output_dir=output_dir,
        mcpack_path=rp_stats.mcpack_path,
        mcaddon_path=mcaddon_path,
        geyser_mappings_dir=mappings_dir,
        converted_items=mapped_items,
        converted_blocks=mapped_blocks,
        converted_textures=rp_stats.textures_written,
        converted_geometries=rp_stats.geometries_written,
        converted_sounds=rp_stats.sounds_written,
        converted_recipes=recipes_converted,
        analyses=analyses,
        logs=logs,
    )
    md_path, json_path = _write_reports(result, mode)
    result.report_markdown_path = md_path
    result.report_json_path = json_path
    return result
