"""Inspect Fabric .jar mods, parse metadata/mixins, and scan JVM class constant pools."""

from __future__ import annotations

import io
import json
import struct
import zipfile
from pathlib import Path
from typing import Any

from .models import (
    CompatibilityFindings,
    CompatibilityTier,
    ModAnalysis,
    ModMetadata,
)

# JVM constant pool tag sizes (excluding tag 1 Utf8 and double-slot 5/6)
_CP_FIXED_SIZES: dict[int, int] = {
    3: 4,   # Integer
    4: 4,   # Float
    7: 2,   # Class
    8: 2,   # String
    9: 4,   # Fieldref
    10: 4,  # Methodref
    11: 4,  # InterfaceMethodref
    12: 4,  # NameAndType
    15: 3,  # MethodHandle
    16: 2,  # MethodType
    17: 4,  # Dynamic
    18: 4,  # InvokeDynamic
    19: 2,  # Module
    20: 2,  # Package
}

_SIGNAL_PATTERNS: dict[str, tuple[str, ...]] = {
    "screen": (
        "net/minecraft/client/gui/screens/Screen",
        "net/minecraft/client/gui/screen/Screen",
        "HandledScreen",
        "AbstractContainerScreen",
        "class_437",  # Intermediary Screen
        "class_465",  # Intermediary HandledScreen
    ),
    "renderer": (
        "BlockEntityRenderer",
        "EntityRenderer",
        "GeoRenderer",
        "GeoEntityRenderer",
        "GeoItemRenderer",
        "RenderSystem",
        "PoseStack",
        "MatrixStack",
        "Iris",
        "Sodium",
        "BufferBuilder",
        "class_4587",  # MatrixStack
        "class_827",   # BlockEntityRenderer
        "class_897",   # EntityRenderer
    ),
    "networking": (
        "ClientPlayNetworking",
        "ServerPlayNetworking",
        "CustomPayload",
        "PayloadTypeRegistry",
        "PacketByteBuf",
        "FriendlyByteBuf",
    ),
    "geyser_floodgate": (
        "org/geysermc/",
        "geysermc/floodgate",
        "FloodgateApi",
        "GeyserApi",
    ),
    "items": (
        "Registries.ITEM",
        "Registry.ITEM",
        "net/minecraft/world/item/Item",
        "net/minecraft/item/Item",
        "class_1792",  # Intermediary Item
        "field_41178", # Registries.ITEM
    ),
    "blocks": (
        "Registries.BLOCK",
        "Registry.BLOCK",
        "net/minecraft/world/level/block/Block",
        "net/minecraft/block/Block",
        "class_2248",  # Intermediary Block
        "field_41175", # Registries.BLOCK
    ),
    "entities": (
        "Registries.ENTITY_TYPE",
        "Registry.ENTITY_TYPE",
        "EntityType",
        "class_1299",  # Intermediary EntityType
    ),
}


def extract_class_utf8_strings(class_bytes: bytes) -> list[str]:
    """Read UTF-8 constant pool entries from a JVM .class file without loading bytecode."""
    if len(class_bytes) < 10 or class_bytes[:4] != b"\xCA\xFE\xBA\xBE":
        return []

    cp_count = struct.unpack_from(">H", class_bytes, 8)[0]
    pos = 10
    strings: list[str] = []
    idx = 1

    while idx < cp_count and pos < len(class_bytes):
        tag = class_bytes[pos]
        pos += 1
        if tag == 1:  # Utf8
            if pos + 2 > len(class_bytes):
                break
            length = struct.unpack_from(">H", class_bytes, pos)[0]
            pos += 2
            if pos + length > len(class_bytes):
                break
            raw = class_bytes[pos : pos + length]
            pos += length
            strings.append(raw.decode("utf-8", errors="replace"))
        elif tag in (5, 6):  # Long / Double take two constant pool slots
            pos += 8
            idx += 1
        elif tag in _CP_FIXED_SIZES:
            pos += _CP_FIXED_SIZES[tag]
        else:
            break
        idx += 1

    return strings


def _safe_json_loads(raw_bytes: bytes) -> dict[str, Any]:
    text = raw_bytes.decode("utf-8-sig", errors="replace")
    try:
        data = json.loads(text)
    except json.JSONDecodeError:
        # Some older mods embed raw newlines inside descriptions
        cleaned = text.replace("\r\n", "\\n").replace("\n", " ")
        data = json.loads(cleaned)
    return data if isinstance(data, dict) else {}


def _normalize_authors(raw_authors: Any) -> list[str]:
    authors: list[str] = []
    if not isinstance(raw_authors, list):
        return authors
    for item in raw_authors:
        if isinstance(item, str):
            authors.append(item)
        elif isinstance(item, dict) and isinstance(item.get("name"), str):
            authors.append(item["name"])
    return authors


def _normalize_entrypoints(raw_ep: Any) -> dict[str, list[str]]:
    result: dict[str, list[str]] = {}
    if not isinstance(raw_ep, dict):
        return result
    for key, entries in raw_ep.items():
        if not isinstance(entries, list):
            continue
        names: list[str] = []
        for entry in entries:
            if isinstance(entry, str):
                names.append(entry)
            elif isinstance(entry, dict) and isinstance(entry.get("value"), str):
                names.append(entry["value"])
        result[key] = names
    return result


def _normalize_mixins(raw_mixins: Any) -> list[str]:
    configs: list[str] = []
    if not isinstance(raw_mixins, list):
        return configs
    for entry in raw_mixins:
        if isinstance(entry, str):
            configs.append(entry)
        elif isinstance(entry, dict) and isinstance(entry.get("config"), str):
            configs.append(entry["config"])
    return configs


def _inspect_mixins(zf: zipfile.ZipFile, mixin_configs: list[str]) -> tuple[int, int, int]:
    client_count = 0
    common_count = 0
    server_count = 0
    archive_names = set(zf.namelist())

    for cfg_name in mixin_configs:
        if cfg_name not in archive_names:
            continue
        try:
            cfg = _safe_json_loads(zf.read(cfg_name))
        except (KeyError, json.JSONDecodeError):
            continue
        common_count += len(cfg.get("mixins", []) or [])
        client_count += len(cfg.get("client", []) or [])
        server_count += len(cfg.get("server", []) or [])

    return client_count, common_count, server_count


def _classify_compatibility(
    metadata: ModMetadata,
    client_mixins: int,
    common_mixins: int,
    server_mixins: int,
    signals: set[str],
    item_models: list[str],
    block_models: list[str],
    textures: list[str],
) -> CompatibilityFindings:
    has_screens = "screen" in signals
    has_renderers = "renderer" in signals
    has_networking = "networking" in signals
    has_geyser = "geyser_floodgate" in signals
    registers_items = "items" in signals or bool(item_models)
    registers_blocks = "blocks" in signals or bool(block_models)
    registers_entities = "entities" in signals

    warnings: list[str] = []
    notes: list[str] = []
    recommendations: list[str] = []

    has_assets = bool(item_models or block_models or textures)
    env = metadata.environment.lower().strip()

    if env == "client" and not metadata.entrypoints.get("main") and not metadata.entrypoints.get("server"):
        tier = CompatibilityTier.CLIENT_ONLY_UNSUPPORTED
        warnings.append(
            "Mod declares environment='client' only. Bedrock clients cannot run Java client mods."
        )
        recommendations.append(
            "Do not install on a dedicated Fabric server; Java players may keep it client-side while Bedrock players join normally."
        )
    elif env == "server" or (
        not has_assets
        and not has_screens
        and not has_renderers
        and client_mixins == 0
        and not registers_items
        and not registers_blocks
        and not registers_entities
    ):
        tier = CompatibilityTier.SERVER_ONLY_COMPATIBLE
        notes.append(
            "Purely server-side behavior detected; works for Bedrock players on a Fabric + Geyser/Floodgate server."
        )
    elif has_assets and not has_screens and not has_renderers and not registers_entities:
        tier = CompatibilityTier.ASSETS_CONVERTIBLE
        notes.append(
            "Mod assets (textures/models/animations/lang/sounds) export to a Bedrock .mcpack for Geyser."
        )
    else:
        tier = CompatibilityTier.PARTIAL_CUSTOM_LOGIC
        notes.append(
            "Server logic runs on Fabric, and static assets/recipes/entities export to Bedrock, but Java client UI/render code needs bridges."
        )

    if client_mixins > 0:
        warnings.append(
            f"Contains {client_mixins} client mixin(s); client-side behavior changes will not execute on Bedrock."
        )
    if has_screens:
        warnings.append(
            "Uses custom Java Screen/GUI classes; Bedrock players need server-side chest GUIs or Floodgate Cumulus Forms."
        )
        recommendations.append(
            "Use the generated bedrock_bridge_template/ (Floodgate + Cumulus Form) or server-side container GUIs for Bedrock players."
        )
    if has_renderers:
        warnings.append(
            "Uses custom Java renderers/shaders/GeckoLib; custom 3D animations or shaders will not convert automatically."
        )
        recommendations.append(
            "Pair with GeyserMC Hydraulic on the server or provide custom Bedrock .geo.json/.animation.json in the resource pack."
        )
    if has_networking:
        warnings.append(
            "Uses custom Fabric networking packets (CustomPayload); Bedrock clients will ignore custom mod packets."
        )
        recommendations.append(
            "Trigger actions via server commands, vanilla container clicks, or Floodgate Forms instead of CustomPayload packets."
        )
    if registers_entities:
        warnings.append(
            "Registers custom entity types; Geyser requires custom entity mappings/behavior definitions to display them on Bedrock."
        )
        recommendations.append(
            "Review generated entity stubs in resource_pack/entity/ and geyser_mappings/*_mappings.json (or map to vanilla fallback entities)."
        )
    if has_geyser:
        notes.append("References Geyser or Floodgate APIs directly.")
    if common_mixins > 0 or server_mixins > 0:
        notes.append(
            f"Server/common mixins ({common_mixins} common, {server_mixins} server) run on the Fabric server."
        )

    return CompatibilityFindings(
        tier=tier,
        client_mixins=client_mixins,
        common_mixins=common_mixins,
        server_mixins=server_mixins,
        has_custom_screens=has_screens,
        has_custom_renderers=has_renderers,
        has_custom_networking=has_networking,
        has_geyser_or_floodgate_api=has_geyser,
        registers_items=registers_items,
        registers_blocks=registers_blocks,
        registers_entities=registers_entities,
        warnings=warnings,
        notes=notes,
        recommendations=recommendations,
        detected_signals=sorted(signals),
    )


def _scan_archive_entries(
    zf: zipfile.ZipFile,
    item_models: set[str],
    block_models: set[str],
    blockstates: set[str],
    textures: set[str],
    mcmeta_files: set[str],
    lang_files: set[str],
    recipe_files: set[str],
    loot_table_files: set[str],
    sound_files: set[str],
    signals: set[str],
    scan_classes: bool = True,
) -> int:
    class_count = 0
    for entry in zf.namelist():
        lower = entry.lower()
        if scan_classes and lower.endswith(".class"):
            class_count += 1
            cp_strings = extract_class_utf8_strings(zf.read(entry))
            joined = "\n".join(cp_strings)
            for signal_name, patterns in _SIGNAL_PATTERNS.items():
                if any(pat in joined for pat in patterns):
                    signals.add(signal_name)
        elif "/models/item/" in lower and lower.endswith(".json"):
            item_models.add(entry)
        elif "/models/block/" in lower and lower.endswith(".json"):
            block_models.add(entry)
        elif "/blockstates/" in lower and lower.endswith(".json"):
            blockstates.add(entry)
        elif "/textures/" in lower and lower.endswith(".png"):
            textures.add(entry)
        elif "/textures/" in lower and lower.endswith(".png.mcmeta"):
            mcmeta_files.add(entry)
        elif "/lang/" in lower and lower.endswith(".json"):
            lang_files.add(entry)
        elif ("/recipes/" in lower or "/recipe/" in lower) and lower.endswith(".json"):
            recipe_files.add(entry)
        elif ("/loot_tables/blocks/" in lower or "/loot_table/blocks/" in lower) and lower.endswith(".json"):
            loot_table_files.add(entry)
        elif "/sounds/" in lower and lower.endswith(".ogg"):
            sound_files.add(entry)
    return class_count


def analyze_fabric_jar(jar_path: Path) -> ModAnalysis:
    """Inspect a Fabric .jar archive (including nested JiJ assets) and return compatibility findings."""
    jar_path = Path(jar_path)
    with zipfile.ZipFile(jar_path, "r") as zf:
        names = zf.namelist()
        if "fabric.mod.json" not in names:
            raise ValueError(f"'{jar_path.name}' does not contain fabric.mod.json (not a Fabric mod JAR).")

        raw_meta = _safe_json_loads(zf.read("fabric.mod.json"))
        mod_id = str(raw_meta.get("id") or jar_path.stem.lower().replace(" ", "_"))
        metadata = ModMetadata(
            mod_id=mod_id,
            name=str(raw_meta.get("name") or mod_id),
            version=str(raw_meta.get("version") or "0.0.0"),
            environment=str(raw_meta.get("environment") or "*"),
            description=str(raw_meta.get("description") or ""),
            authors=_normalize_authors(raw_meta.get("authors")),
            entrypoints=_normalize_entrypoints(raw_meta.get("entrypoints")),
            depends=raw_meta.get("depends") if isinstance(raw_meta.get("depends"), dict) else {},
            mixin_configs=_normalize_mixins(raw_meta.get("mixins")),
            icon_path=raw_meta.get("icon") if isinstance(raw_meta.get("icon"), str) else None,
        )

        client_mixins, common_mixins, server_mixins = _inspect_mixins(zf, metadata.mixin_configs)

        item_models: set[str] = set()
        block_models: set[str] = set()
        blockstates: set[str] = set()
        textures: set[str] = set()
        mcmeta_files: set[str] = set()
        lang_files: set[str] = set()
        recipe_files: set[str] = set()
        loot_table_files: set[str] = set()
        sound_files: set[str] = set()
        nested_jars = sorted(
            e for e in names if e.lower().startswith("meta-inf/jars/") and e.lower().endswith(".jar")
        )
        signals: set[str] = set()

        class_count = _scan_archive_entries(
            zf=zf,
            item_models=item_models,
            block_models=block_models,
            blockstates=blockstates,
            textures=textures,
            mcmeta_files=mcmeta_files,
            lang_files=lang_files,
            recipe_files=recipe_files,
            loot_table_files=loot_table_files,
            sound_files=sound_files,
            signals=signals,
            scan_classes=True,
        )

        # Also inspect nested Fabric JARs for bundled assets/data
        for nj in nested_jars:
            try:
                with zipfile.ZipFile(io.BytesIO(zf.read(nj)), "r") as nzf:
                    if "fabric.mod.json" in nzf.namelist():
                        _scan_archive_entries(
                            zf=nzf,
                            item_models=item_models,
                            block_models=block_models,
                            blockstates=blockstates,
                            textures=textures,
                            mcmeta_files=mcmeta_files,
                            lang_files=lang_files,
                            recipe_files=recipe_files,
                            loot_table_files=loot_table_files,
                            sound_files=sound_files,
                            signals=signals,
                            scan_classes=False,
                        )
            except zipfile.BadZipFile:
                continue

        findings = _classify_compatibility(
            metadata=metadata,
            client_mixins=client_mixins,
            common_mixins=common_mixins,
            server_mixins=server_mixins,
            signals=signals,
            item_models=sorted(item_models),
            block_models=sorted(block_models),
            textures=sorted(textures),
        )

        return ModAnalysis(
            jar_path=jar_path,
            metadata=metadata,
            findings=findings,
            item_models=sorted(item_models),
            block_models=sorted(block_models),
            blockstates=sorted(blockstates),
            textures=sorted(textures),
            mcmeta_files=sorted(mcmeta_files),
            lang_files=sorted(lang_files),
            recipe_files=sorted(recipe_files),
            loot_table_files=sorted(loot_table_files),
            sound_files=sorted(sound_files),
            class_count=class_count,
            nested_jars=nested_jars,
        )
