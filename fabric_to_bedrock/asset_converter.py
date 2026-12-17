"""Convert Java Fabric mod assets (including nested JiJ, parents, blockstates, flipbooks, entities) into a Bedrock .mcpack."""

from __future__ import annotations

import io
import json
import struct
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
    handheld_items: set[str] = field(default_factory=set)
    terrain_textures: dict[str, str] = field(default_factory=dict)
    block_definitions: dict[str, dict[str, Any]] = field(default_factory=dict)
    entity_ids: list[str] = field(default_factory=list)
    geometries_written: int = 0
    textures_written: int = 0
    animations_written: int = 0
    entities_written: int = 0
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


def _read_png_dimensions(png_bytes: bytes) -> tuple[int, int] | None:
    """Read (width, height) from a PNG IHDR chunk without external image libraries."""
    if len(png_bytes) < 24 or png_bytes[:8] != b"\x89PNG\r\n\x1a\n":
        return None
    if png_bytes[12:16] != b"IHDR":
        return None
    width, height = struct.unpack_from(">II", png_bytes, 16)
    if width <= 0 or height <= 0:
        return None
    return width, height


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
        elif key.startswith(f"entity.{mod_id}."):
            entity_name = key.removeprefix(f"entity.{mod_id}.")
            lines.append(f"entity.{mod_id}:{entity_name}.name={clean_val}")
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


def _resolve_model_with_parents(
    model_entry: str,
    model_cache: dict[str, dict[str, Any]],
    default_ns: str,
    depth: int = 0,
) -> tuple[dict[str, Any], bool]:
    """Resolve `parent` inheritance inside the JAR and detect handheld parent."""
    raw = model_cache.get(model_entry, {})
    if not raw or depth > 8:
        return dict(raw), False

    parent_ref = raw.get("parent")
    is_handheld = False
    merged_textures: dict[str, Any] = {}
    elements = raw.get("elements")

    if isinstance(parent_ref, str):
        if "handheld" in parent_ref.lower():
            is_handheld = True
        parsed = _resolve_texture_ref(parent_ref, default_ns)
        if parsed:
            p_ns, p_rel = parsed
            parent_path = f"assets/{p_ns}/models/{p_rel}.json"
            if parent_path in model_cache:
                parent_resolved, parent_handheld = _resolve_model_with_parents(
                    parent_path, model_cache, p_ns, depth + 1
                )
                is_handheld = is_handheld or parent_handheld
                if isinstance(parent_resolved.get("textures"), dict):
                    merged_textures.update(parent_resolved["textures"])
                if not elements and parent_resolved.get("elements"):
                    elements = parent_resolved["elements"]

    if isinstance(raw.get("textures"), dict):
        merged_textures.update(raw["textures"])

    # Resolve '#var' texture references against merged_textures
    for slot, val in list(merged_textures.items()):
        if isinstance(val, str) and val.startswith("#"):
            target_key = val[1:]
            if target_key in merged_textures and not str(merged_textures[target_key]).startswith("#"):
                merged_textures[slot] = merged_textures[target_key]

    result = dict(raw)
    result["textures"] = merged_textures
    if elements is not None:
        result["elements"] = elements
    return result, is_handheld


def _collect_archive_files(analysis: ModAnalysis) -> dict[str, bytes]:
    """Read asset/data files from the primary JAR and any nested Fabric sub-JARs."""
    file_map: dict[str, bytes] = {}
    with zipfile.ZipFile(analysis.jar_path, "r") as zf:
        for entry in zf.namelist():
            low = entry.lower()
            if low.startswith(("assets/", "data/")) or entry == analysis.metadata.icon_path:
                file_map[entry] = zf.read(entry)
        for nj in analysis.nested_jars:
            try:
                with zipfile.ZipFile(io.BytesIO(zf.read(nj)), "r") as nzf:
                    if "fabric.mod.json" not in nzf.namelist():
                        continue
                    for entry in nzf.namelist():
                        if entry.lower().startswith(("assets/", "data/")):
                            file_map.setdefault(entry, nzf.read(entry))
            except zipfile.BadZipFile:
                continue
    return file_map


def _extract_blockstate_models(bs_json: dict[str, Any], default_ns: str) -> list[str]:
    """Extract referenced block model paths from a Java blockstate JSON."""
    models: list[str] = []

    def _add_model_ref(obj: Any) -> None:
        if isinstance(obj, dict) and isinstance(obj.get("model"), str):
            parsed = _resolve_texture_ref(obj["model"], default_ns)
            if parsed:
                ns, rel = parsed
                models.append(f"assets/{ns}/models/{rel}.json")
        elif isinstance(obj, list):
            for item in obj:
                _add_model_ref(item)

    variants = bs_json.get("variants")
    if isinstance(variants, dict):
        for val in variants.values():
            _add_model_ref(val)
    multipart = bs_json.get("multipart")
    if isinstance(multipart, list):
        for part in multipart:
            if isinstance(part, dict):
                _add_model_ref(part.get("apply"))
    return models


def _write_entity_stub(
    rp_dir: Path,
    mod_id: str,
    entity_name: str,
    texture_rel_no_ext: str,
) -> str:
    """Create a Bedrock client entity definition stub and shared render controller."""
    rc_dir = rp_dir / "render_controllers"
    rc_dir.mkdir(parents=True, exist_ok=True)
    rc_id = f"controller.render.{mod_id}.default"
    rc_path = rc_dir / f"{mod_id}_default.render_controllers.json"
    if not rc_path.exists():
        rc_payload = {
            "format_version": "1.8.0",
            "render_controllers": {
                rc_id: {
                    "geometry": "Geometry.default",
                    "materials": [{"*": "Material.default"}],
                    "textures": ["Texture.default"],
                }
            },
        }
        rc_path.write_text(json.dumps(rc_payload, indent=2), encoding="utf-8")

    entity_id = f"{mod_id}:{entity_name}"
    entity_payload = {
        "format_version": "1.10.0",
        "minecraft:client_entity": {
            "description": {
                "identifier": entity_id,
                "materials": {"default": "entity_alphatest"},
                "textures": {"default": texture_rel_no_ext},
                "geometry": {"default": "geometry.humanoid.custom"},
                "render_controllers": [rc_id],
            }
        },
    }
    ent_dir = rp_dir / "entity"
    ent_dir.mkdir(parents=True, exist_ok=True)
    (ent_dir / f"{mod_id}_{entity_name}.entity.json").write_text(
        json.dumps(entity_payload, indent=2),
        encoding="utf-8",
    )
    return entity_id


def build_bedrock_resource_pack(
    analyses: list[ModAnalysis],
    output_dir: Path,
    pack_name: str = "FabricToBedrockPack",
    pack_description: str = "Converted Fabric mod assets for Geyser/Bedrock",
) -> BedrockPackBuildStats:
    """Convert assets from analyzed Fabric JARs (including nested JiJ) into a Bedrock .mcpack."""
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
    flipbook_textures: list[dict[str, Any]] = []
    lang_buckets: dict[str, list[str]] = {}
    icon_written = False

    for analysis in analyses:
        mod_id = analysis.metadata.mod_id
        file_map = _collect_archive_files(analysis)

        # Pack icon
        if not icon_written and analysis.metadata.icon_path:
            icon_entry = analysis.metadata.icon_path.lstrip("/")
            if icon_entry in file_map:
                (rp_dir / "pack_icon.png").write_bytes(file_map[icon_entry])
                icon_written = True

        # Pre-load model JSON cache for parent inheritance resolution
        model_cache: dict[str, dict[str, Any]] = {}
        for entry, raw_bytes in file_map.items():
            if "/models/" in entry.lower() and entry.lower().endswith(".json"):
                try:
                    parsed = json.loads(raw_bytes.decode("utf-8", errors="replace"))
                    if isinstance(parsed, dict):
                        model_cache[entry] = parsed
                except json.JSONDecodeError:
                    continue

        # Copy textures & process .png.mcmeta flipbook animations + entity textures
        for tex_entry in analysis.textures:
            raw_png = file_map.get(tex_entry)
            if raw_png is None:
                continue
            parts = tex_entry.split("/")
            if len(parts) < 4 or parts[0] != "assets" or parts[2] != "textures":
                continue
            ns = parts[1]
            rel_tex = "/".join(parts[3:])
            dest = rp_dir / "textures" / ns / rel_tex
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_bytes(raw_png)
            stats.textures_written += 1

            stem = Path(rel_tex).stem
            tex_id = f"{ns}_{stem}"
            bedrock_tex_path = f"textures/{ns}/{rel_tex[:-4]}"
            if rel_tex.startswith("item/"):
                item_texture_data.setdefault(tex_id, {"textures": bedrock_tex_path})
            elif rel_tex.startswith("block/"):
                terrain_texture_data.setdefault(tex_id, {"textures": bedrock_tex_path})
                mcmeta_entry = f"{tex_entry}.mcmeta"
                if mcmeta_entry in file_map:
                    try:
                        mcmeta = json.loads(file_map[mcmeta_entry].decode("utf-8", errors="replace"))
                    except json.JSONDecodeError:
                        mcmeta = {}
                    anim = mcmeta.get("animation") if isinstance(mcmeta, dict) else None
                    if isinstance(anim, dict):
                        ticks = max(1, int(anim.get("frametime", 1)))
                        dims = _read_png_dimensions(raw_png)
                        if dims and dims[1] > dims[0]:
                            flipbook_textures.append(
                                {
                                    "flipbook_texture": bedrock_tex_path,
                                    "atlas_tile": tex_id,
                                    "ticks_per_frame": ticks,
                                    "replicate": 1,
                                }
                            )
                            stats.animations_written += 1
            elif rel_tex.startswith("entity/"):
                entity_id = _write_entity_stub(rp_dir, ns, stem, bedrock_tex_path)
                if entity_id not in stats.entity_ids:
                    stats.entity_ids.append(entity_id)
                    stats.entities_written += 1

        # Item models (with parent inheritance)
        for model_entry in analysis.item_models:
            item_name = Path(model_entry).stem
            resolved_model, is_handheld = _resolve_model_with_parents(model_entry, model_cache, mod_id)
            tex_map = _extract_model_textures(resolved_model, mod_id)
            primary = tex_map.get("layer0") or next(iter(tex_map.values()), None)
            tex_key = f"{mod_id}_{item_name}"
            if primary:
                item_texture_data[tex_key] = {"textures": primary}
                stats.item_textures[f"{mod_id}:{item_name}"] = primary
            if is_handheld:
                stats.handheld_items.add(f"{mod_id}:{item_name}")

        # Block models (direct + blockstates mapping)
        block_targets: dict[str, str] = {}
        for model_entry in analysis.block_models:
            block_targets[Path(model_entry).stem] = model_entry
        for bs_entry in analysis.blockstates:
            bs_raw = file_map.get(bs_entry)
            if not bs_raw:
                continue
            try:
                bs_json = json.loads(bs_raw.decode("utf-8", errors="replace"))
            except json.JSONDecodeError:
                continue
            if isinstance(bs_json, dict):
                refs = _extract_blockstate_models(bs_json, mod_id)
                for ref in refs:
                    if ref in model_cache:
                        block_targets.setdefault(Path(bs_entry).stem, ref)
                        break

        for block_name, model_entry in sorted(block_targets.items()):
            resolved_model, _ = _resolve_model_with_parents(model_entry, model_cache, mod_id)
            tex_map = _extract_model_textures(resolved_model, mod_id)
            if tex_map:
                side_keys: dict[str, str] = {}
                for face, tex_path in tex_map.items():
                    slot_key = f"{mod_id}_{block_name}_{face}"
                    terrain_texture_data[slot_key] = {"textures": tex_path}
                    side_keys[face] = slot_key

                all_tex = side_keys.get("all")
                if all_tex:
                    blocks_json[f"{mod_id}:{block_name}"] = {"textures": all_tex, "sound": "stone"}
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

            elements = resolved_model.get("elements")
            if isinstance(elements, list) and elements:
                geo = _java_elements_to_bedrock_geometry(mod_id, block_name, elements)
                geo_path = rp_dir / "models" / "blocks" / f"{mod_id}_{block_name}.geo.json"
                geo_path.parent.mkdir(parents=True, exist_ok=True)
                geo_path.write_text(json.dumps(geo, indent=2), encoding="utf-8")
                stats.geometries_written += 1

        # Lang files -> texts/<locale>.lang
        for lang_entry in analysis.lang_files:
            locale_raw = Path(lang_entry).stem.lower()
            locale = _LANG_LOCALE_MAP.get(locale_raw)
            raw_lang_bytes = file_map.get(lang_entry)
            if not locale or not raw_lang_bytes:
                continue
            try:
                raw_lang = json.loads(raw_lang_bytes.decode("utf-8", errors="replace"))
            except json.JSONDecodeError:
                continue
            if isinstance(raw_lang, dict):
                lang_buckets.setdefault(locale, []).extend(_convert_lang_entries(mod_id, raw_lang))

        # Sounds & sounds.json
        for sound_entry in analysis.sound_files:
            raw_ogg = file_map.get(sound_entry)
            if raw_ogg is None:
                continue
            parts = sound_entry.split("/")
            if len(parts) < 4 or parts[0] != "assets" or parts[2] != "sounds":
                continue
            ns = parts[1]
            rel_sound = "/".join(parts[3:])
            dest = rp_dir / "sounds" / ns / rel_sound
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_bytes(raw_ogg)
            stats.sounds_written += 1

        sounds_json_entry = f"assets/{mod_id}/sounds.json"
        if sounds_json_entry in file_map:
            try:
                raw_sounds = json.loads(file_map[sounds_json_entry].decode("utf-8", errors="replace"))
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
            f"{len(analysis.item_models)} item model(s), {len(block_targets)} block(s)."
        )

    # manifest.json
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

    # Atlases & flipbooks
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
    if flipbook_textures:
        (tex_dir / "flipbook_textures.json").write_text(
            json.dumps(flipbook_textures, indent=2),
            encoding="utf-8",
        )

    if len(blocks_json) > 1:
        (rp_dir / "blocks.json").write_text(json.dumps(blocks_json, indent=2), encoding="utf-8")

    if sound_definitions:
        sounds_dir = rp_dir / "sounds"
        sounds_dir.mkdir(parents=True, exist_ok=True)
        (sounds_dir / "sound_definitions.json").write_text(
            json.dumps({"format_version": "1.14.0", "sound_definitions": sound_definitions}, indent=2),
            encoding="utf-8",
        )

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

    with zipfile.ZipFile(stats.mcpack_path, "w", compression=zipfile.ZIP_DEFLATED) as out_zip:
        for file_path in sorted(rp_dir.rglob("*")):
            if file_path.is_file():
                out_zip.write(file_path, arcname=file_path.relative_to(rp_dir).as_posix())

    return stats
