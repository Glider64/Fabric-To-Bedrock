"""Shared data models for Fabric mod analysis and Bedrock conversion."""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path
from typing import Any


class CompatibilityTier(str, Enum):
    SERVER_ONLY_COMPATIBLE = "SERVER_ONLY_COMPATIBLE"
    ASSETS_CONVERTIBLE = "ASSETS_CONVERTIBLE"
    PARTIAL_CUSTOM_LOGIC = "PARTIAL_CUSTOM_LOGIC"
    CLIENT_ONLY_UNSUPPORTED = "CLIENT_ONLY_UNSUPPORTED"


class ConversionMode(str, Enum):
    GEYSER_PACK = "geyser"
    STANDALONE_MCADDON = "mcaddon"


@dataclass
class ModMetadata:
    mod_id: str
    name: str
    version: str
    environment: str = "*"
    description: str = ""
    authors: list[str] = field(default_factory=list)
    entrypoints: dict[str, list[str]] = field(default_factory=dict)
    depends: dict[str, Any] = field(default_factory=dict)
    mixin_configs: list[str] = field(default_factory=list)
    icon_path: str | None = None


@dataclass
class CompatibilityFindings:
    tier: CompatibilityTier
    client_mixins: int = 0
    common_mixins: int = 0
    server_mixins: int = 0
    has_custom_screens: bool = False
    has_custom_renderers: bool = False
    has_custom_networking: bool = False
    has_geyser_or_floodgate_api: bool = False
    registers_items: bool = False
    registers_blocks: bool = False
    registers_entities: bool = False
    warnings: list[str] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)
    recommendations: list[str] = field(default_factory=list)
    detected_signals: list[str] = field(default_factory=list)


@dataclass
class ModAnalysis:
    jar_path: Path
    metadata: ModMetadata
    findings: CompatibilityFindings
    item_models: list[str] = field(default_factory=list)
    block_models: list[str] = field(default_factory=list)
    blockstates: list[str] = field(default_factory=list)
    textures: list[str] = field(default_factory=list)
    mcmeta_files: list[str] = field(default_factory=list)
    lang_files: list[str] = field(default_factory=list)
    recipe_files: list[str] = field(default_factory=list)
    loot_table_files: list[str] = field(default_factory=list)
    sound_files: list[str] = field(default_factory=list)
    class_count: int = 0
    nested_jars: list[str] = field(default_factory=list)


@dataclass
class ConversionResult:
    output_dir: Path
    mcpack_path: Path | None = None
    mcaddon_path: Path | None = None
    geyser_mappings_dir: Path | None = None
    bridge_dir: Path | None = None
    report_markdown_path: Path | None = None
    report_json_path: Path | None = None
    converted_items: int = 0
    converted_blocks: int = 0
    converted_textures: int = 0
    converted_animations: int = 0
    converted_geometries: int = 0
    converted_entities: int = 0
    converted_sounds: int = 0
    converted_recipes: int = 0
    converted_loot_tables: int = 0
    analyses: list[ModAnalysis] = field(default_factory=list)
    logs: list[str] = field(default_factory=list)
