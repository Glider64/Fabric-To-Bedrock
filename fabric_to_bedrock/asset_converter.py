"""Convert Java Fabric mod assets into a Bedrock Resource Pack (.mcpack)."""

from __future__ import annotations

import json
import uuid
import zipfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .models import ModAnalysis

_LANG_LOCALE_MAP: dict[str, str] = {
    "en_us": "en_US",
    "en_gb": "en_GB",
    "es_es": "es_ES",
    "es_mx": "es_MX",
    "fr_fr": "fr_FR",
    "de_de": "de_DE",
    "pt_br": "pt_BR",
    "ja_jp": "ja_JP",
    "ko_kr": "ko_KR",
    "zh_cn": "zh_CN",
    "zh_tw": "zh_TW",
    "ru_ru": "ru_RU",
    "it_it": "it_IT",
}


@dataclass
class BedrockPackBuildStats:
    rp_dir: Path
    mcpack_path: Path
    header_uuid: str
    header_version: list[int]
    item_textures: dict[str, str] = field(default_factory=dict)
    terrain_textures: dict[str, str] = field(default_factory=dict)
    block_definitions: dict[str, dict[str, Any]] = field(default_factory=dict)
    geometries_written: int = 0
    textures_written: int = 0
    sounds_written: int = 0
    logs: list[str] = field(default_factory=list)


def deterministic_uuid(seed: str) -> str:
    return str(uuid.uuid5(uuid.NAMESPACE_DNS, f"fabric-to-bedrock:{seed}"))


def _resolve_texture_ref(ref: str, default_namespace: str) -> tuple[str, str] | None:
    if not ref or ref.startswith("#"):
        return None
    if ":" in ref:
        ns, rel = ref.split(":", 1)
    else:
        ns, rel = default_namespace, ref
    if ns == "minecraft":
        return None
    return ns, rel.lstrip("/")


def _java_elements_to_bedrock_geometry(
    mod_id: str,
    block_name: str,
    elements: list[dict[str, Any]],
) -> dict[str, Any]:
    cubes: list[dict[str, Any]] = []
    for elem in elements:
        frm = elem.get("from")
        to = elem.get("to")
        if (
            not isinstance(frm, list)
            or not isinstance(to, list)
            or len(frm) != 3
            or len(to) != 3
        ):
            continue
        origin = [
            round(float(frm[0]) - 8.0, 4),
            round(float(frm[1]), 4),
            round(float(frm[2]) - 8.0, 4),
        ]
        size = [
            round(float(to[0]) - float(frm[0]), 4),
            round(float(to[1]) - float(frm[1]), 4),
            round(float(to[2]) - float(frm[2]), 4),
        ]
        cubes.append({"origin": origin, "size": size, "uv": [0, 0]})

    return {
        "format_version": "1.12.0",
        "minecraft:geometry": [
            {
                "description": {
                    "identifier": f"geometry.{mod_id}.{block_name}",
                    "texture_width": 16,
                    "texture_height": 16,
                    "visible_bounds_width": 2,
                    "visible_bounds_height": 2,
                    "visible_bounds_offset": [0, 0.5, 0],
                },
                "bones": [
                    {
                        "name": "root",
                        "pivot": [0, 0, 0],
                        "cubes": cubes,
                    }
                ],
            }
        ],
    }


def _convert_lang_entries(mod_id: str, raw_lang: dict[str, Any]) -> list[str]:
    lines: list[str] = []
    for key, value in sorted(raw_lang.items()):
        if not isinstance(value, str):
            continue
        clean_val = value.replace("\r\n", " ").replace("\n", " ")
        if key.startswith(f"item.{mod_id}."):
            item_name = key.removeprefix(f"item.{mod_id}.")
            lines.append(f"item.{mod_id}:{item_name}.name={clean_val}")
        elif key.startswith(f"block.{mod_id}."):
            block_name = key.removeprefix(f"block.{mod_id}.")
            lines.append(f"tile.{mod_id}:{block_name}.name={clean_val}")
        else:
            lines.append(f"{key}={clean_val}")
    return lines


def _extract_model_textures(
    model_json: dict[str, Any],
    mod_id: str,
) -> dict[str, str]:
    resolved: dict[str, str] = {}
    textures = model_json.get("textures")
    if not isinstance(textures, dict):
        return resolved
    for slot, ref in textures.items():
        if not isinstance(ref, str):
            continue
        parsed = _resolve_texture_ref(ref, mod_id)
        if parsed is None:
            continue
        ns, rel = parsed
        resolved[slot] = f"textures/{ns}/{rel}"
    return resolved


def build_bedrock_resource_pack(
    analyses: list[ModAnalysis],
    output_dir: Path,
    pack_name: str = "FabricToBedrockPack",
    pack_description: str = "Converted Fabric mod assets for Geyser/Bedrock",
) -> BedrockPackBuildStats:
    """Convert assets from one or more analyzed Fabric JARs into a Bedrock .mcpack."""
    output_dir = Path(output_dir)
    rp_dir = output_dir / "resource_pack"
    rp_dir.mkdir(parents=True, exist_ok=True)

    header_uuid = deterministic_uuid(f"{pack_name}:rp_header")
    module_uuid = deterministic_uuid(f"{pack_name}:rp_module")
    header_version = [1, 0, 0]

    stats = BedrockPackBuildStats(
        rp_dir=rp_dir,
        mcpack_path=output_dir / f"{pack_name}.mcpack",
        header_uuid=header_uuid,
        header_version=header_version,
    )

    item_texture_data: dict[str, dict[str, str]] = {}
    terrain_texture_data: dict[str, dict[str, str]] = {}
    blocks_json: dict[str, Any] = {"format_version": [1, 1, 0]}
    sound_definitions: dict[str, Any] = {}
    lang_buckets: dict[str, list[str]] = {}
    icon_written = False

    for analysis in analyses:
        mod_id = analysis.metadata.mod_id
        with zipfile.ZipFile(analysis.jar_path, "r") as zf:
            archive_names = set(zf.namelist())

            # Pack icon from the first mod with a valid PNG icon
            if not icon_written and analysis.metadata.icon_path:
                icon_entry = analysis.metadata.icon_path.lstrip("/")
                if icon_entry in archive_names:
                    (rp_dir / "pack_icon.png").write_bytes(zf.read(icon_entry))
                    icon_written = True

            # Copy all PNG textures under assets/<ns>/textures/... -> textures/<ns>/...
            for tex_entry in analysis.textures:
                parts = tex_entry.split("/")
                # assets/<ns>/textures/<subpath...>
                if len(parts) < 4 or parts[0] != "assets" or parts[2] != "textures":
                    continue
                ns = parts[1]
                rel_tex = "/".join(parts[3:])
                dest = rp_dir / "textures" / ns / rel_tex
                dest.parent.mkdir(parents=True, exist_ok=True)
                dest.write_bytes(zf.read(tex_entry))
                stats.textures_written += 1

                # Register direct item/block textures even if no model JSON references them
                stem = Path(rel_tex).stem
                tex_id = f"{ns}_{stem}"
                bedrock_tex_path = f"textures/{ns}/{rel_tex[:-4]}"
                if rel_tex.startswith("item/"):
                    item_texture_data.setdefault(tex_id, {"textures": bedrock_tex_path})
                elif rel_tex.startswith("block/"):
                    terrain_texture_data.setdefault(tex_id, {"textures": bedrock_tex_path})

            # Parse item models -> item_texture.json
            for model_entry in analysis.item_models:
                item_name = Path(model_entry).stem
                try:
                    model_json = json.loads(zf.read(model_entry).decode("utf-8", errors="replace"))
                except json.JSONDecodeError:
                    continue
                tex_map = _extract_model_textures(model_json, mod_id)
                primary = tex_map.get("layer0") or next(iter(tex_map.values()), None)
                tex_key = f"{mod_id}_{item_name}"
                if primary:
                    item_texture_data[tex_key] = {"textures": primary}
                    stats.item_textures[f"{mod_id}:{item_name}"] = primary

            # Parse block models -> terrain_texture.json + blocks.json + optional geometry
            for model_entry in analysis.block_models:
                block_name = Path(model_entry).stem
                try:
                    model_json = json.loads(zf.read(model_entry).decode("utf-8", errors="replace"))
                except json.JSONDecodeError:
                    continue
                tex_map = _extract_model_textures(model_json, mod_id)
                if tex_map:
                    side_keys: dict[str, str] = {}
                    for face, tex_path in tex_map.items():
                        slot_key = f"{mod_id}_{block_name}_{face}"
                        terrain_texture_data[slot_key] = {"textures": tex_path}
                        side_keys[face] = slot_key

                    all_tex = side_keys.get("all")
                    if all_tex:
                        blocks_json[f"{mod_id}:{block_name}"] = {
                            "textures": all_tex,
                            "sound": "stone",
                        }
                    else:
                        default_tex = next(iter(side_keys.values()))
                        blocks_json[f"{mod_id}:{block_name}"] = {
                            "textures": {
                                "up": side_keys.get("top", side_keys.get("up", default_tex)),
                                "down": side_keys.get("bottom", side_keys.get("down", default_tex)),
                                "side": side_keys.get("side", default_tex),
                            },
                            "sound": "stone",
                        }
                    stats.terrain_textures[f"{mod_id}:{block_name}"] = next(iter(tex_map.values()))
                    stats.block_definitions[f"{mod_id}:{block_name}"] = blocks_json[f"{mod_id}:{block_name}"]

                elements = model_json.get("elements")
                if isinstance(elements, list) and elements:
                    geo = _java_elements_to_bedrock_geometry(mod_id, block_name, elements)
                    geo_path = rp_dir / "models" / "blocks" / f"{mod_id}_{block_name}.geo.json"
                    geo_path.parent.mkdir(parents=True, exist_ok=True)
                    geo_path.write_text(json.dumps(geo, indent=2), encoding="utf-8")
                    stats.geometries_written += 1

            # Convert lang files -> texts/<locale>.lang
            for lang_entry in analysis.lang_files:
                locale_raw = Path(lang_entry).stem.lower()
                locale = _LANG_LOCALE_MAP.get(locale_raw)
                if not locale:
                    continue
                try:
                    raw_lang = json.loads(zf.read(lang_entry).decode("utf-8", errors="replace"))
                except json.JSONDecodeError:
                    continue
                if isinstance(raw_lang, dict):
                    lang_buckets.setdefault(locale, []).extend(
                        _convert_lang_entries(mod_id, raw_lang)
                    )

            # Copy sounds & convert sounds.json -> sound_definitions.json
            for sound_entry in analysis.sound_files:
                parts = sound_entry.split("/")
                if len(parts) < 4 or parts[0] != "assets" or parts[2] != "sounds":
                    continue
                ns = parts[1]
                rel_sound = "/".join(parts[3:])
                dest = rp_dir / "sounds" / ns / rel_sound
                dest.parent.mkdir(parents=True, exist_ok=True)
                dest.write_bytes(zf.read(sound_entry))
                stats.sounds_written += 1

            sounds_json_entry = f"assets/{mod_id}/sounds.json"
            if sounds_json_entry in archive_names:
                try:
                    raw_sounds = json.loads(
                        zf.read(sounds_json_entry).decode("utf-8", errors="replace")
                    )
                except json.JSONDecodeError:
                    raw_sounds = {}
                if isinstance(raw_sounds, dict):
                    for event_name, event_cfg in raw_sounds.items():
                        if not isinstance(event_cfg, dict):
                            continue
                        sound_entries = []
                        for s_item in event_cfg.get("sounds", []) or []:
                            s_name = s_item if isinstance(s_item, str) else s_item.get("name")
                            if not isinstance(s_name, str):
                                continue
                            parsed = _resolve_texture_ref(s_name, mod_id)
                            if parsed:
                                ns, rel = parsed
                                sound_entries.append({"name": f"sounds/{ns}/{rel}"})
                        if sound_entries:
                            sound_definitions[f"{mod_id}.{event_name}"] = {
                                "category": "neutral",
                                "sounds": sound_entries,
                            }

        stats.logs.append(
            f"[{mod_id}] Processed {len(analysis.textures)} texture(s), "
            f"{len(analysis.item_models)} item model(s), {len(analysis.block_models)} block model(s)."
        )

    # Write manifest.json
    manifest = {
        "format_version": 2,
        "header": {
            "name": pack_name,
            "description": pack_description,
            "uuid": header_uuid,
            "version": header_version,
            "min_engine_version": [1, 20, 0],
        },
        "modules": [
            {
                "description": pack_description,
                "type": "resources",
                "uuid": module_uuid,
                "version": header_version,
            }
        ],
    }
    (rp_dir / "manifest.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")

    # Write item_texture.json & terrain_texture.json
    tex_dir = rp_dir / "textures"
    tex_dir.mkdir(parents=True, exist_ok=True)
    (tex_dir / "item_texture.json").write_text(
        json.dumps(
            {
                "resource_pack_name": pack_name,
                "texture_name": "atlas.items",
                "texture_data": item_texture_data,
            },
            indent=2,
        ),
        encoding="utf-8",
    )
    (tex_dir / "terrain_texture.json").write_text(
        json.dumps(
            {
                "resource_pack_name": pack_name,
                "texture_name": "atlas.terrain",
                "padding": 8,
                "num_mip_levels": 4,
                "texture_data": terrain_texture_data,
            },
            indent=2,
        ),
        encoding="utf-8",
    )

    if len(blocks_json) > 1:
        (rp_dir / "blocks.json").write_text(json.dumps(blocks_json, indent=2), encoding="utf-8")

    if sound_definitions:
        sounds_dir = rp_dir / "sounds"
        sounds_dir.mkdir(parents=True, exist_ok=True)
        (sounds_dir / "sound_definitions.json").write_text(
            json.dumps(
                {"format_version": "1.14.0", "sound_definitions": sound_definitions},
                indent=2,
            ),
            encoding="utf-8",
        )

    # Write texts/languages.json & *.lang
    texts_dir = rp_dir / "texts"
    texts_dir.mkdir(parents=True, exist_ok=True)
    if not lang_buckets:
        lang_buckets["en_US"] = []
    (texts_dir / "languages.json").write_text(
        json.dumps(sorted(lang_buckets.keys()), indent=2),
        encoding="utf-8",
    )
    for locale, lines in lang_buckets.items():
        (texts_dir / f"{locale}.lang").write_text("\n".join(lines) + "\n", encoding="utf-8")

    # Package as .mcpack
    with zipfile.ZipFile(stats.mcpack_path, "w", compression=zipfile.ZIP_DEFLATED) as out_zip:
        for file_path in sorted(rp_dir.rglob("*")):
            if file_path.is_file():
                out_zip.write(file_path, arcname=file_path.relative_to(rp_dir).as_posix())

    return stats
