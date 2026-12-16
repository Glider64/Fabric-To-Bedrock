"""CLI interface for Fabric-to-Bedrock converter and compatibility analyzer."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from .geyser_mapper import convert_fabric_mods
from .jar_inspector import analyze_fabric_jar
from .models import ConversionMode
from .modrinth import (
    download_from_mrpack,
    download_modrinth_mod,
    parse_modrinth_ref,
    search_modrinth_fabric,
)


def collect_jar_paths(inputs: list[Path]) -> list[Path]:
    jars: list[Path] = []
    seen: set[Path] = set()
    for p in inputs:
        resolved = p.expanduser().resolve()
        if resolved.is_dir():
            for child in sorted(resolved.glob("*.jar")):
                if child not in seen:
                    seen.add(child)
                    jars.append(child)
        elif resolved.is_file() and resolved.suffix.lower() == ".jar":
            if resolved not in seen:
                seen.add(resolved)
                jars.append(resolved)
        else:
            raise FileNotFoundError(f"Input path not found or not a .jar/directory: {p}")
    return jars


def resolve_input_sources(
    inputs: list[str],
    download_dir: Path,
    mc_version: str | None = None,
    treat_bare_as_modrinth: bool = False,
) -> list[Path]:
    """Resolve local .jar/folders, .mrpack files, and Modrinth URLs/slugs into local .jar paths."""
    jars: list[Path] = []
    seen: set[Path] = set()

    def _add(p: Path) -> None:
        rp = p.resolve()
        if rp not in seen:
            seen.add(rp)
            jars.append(rp)

    for raw in inputs:
        mr_ref = parse_modrinth_ref(raw)
        if mr_ref is not None:
            jar_path, resolved = download_modrinth_mod(raw, download_dir, mc_version=mc_version)
            print(f"[Modrinth] Downloaded {resolved.filename} (v{resolved.version_number})")
            _add(jar_path)
            continue

        candidate = Path(raw).expanduser()
        if candidate.exists():
            resolved_path = candidate.resolve()
            if resolved_path.is_dir():
                for jar in collect_jar_paths([resolved_path]):
                    _add(jar)
            elif resolved_path.suffix.lower() == ".mrpack":
                print(f"[Modrinth] Extracting and downloading mods from {resolved_path.name}...")
                for jar in download_from_mrpack(resolved_path, download_dir):
                    _add(jar)
            elif resolved_path.suffix.lower() == ".jar":
                _add(resolved_path)
            else:
                raise FileNotFoundError(f"Unsupported file type: {raw}")
            continue

        if treat_bare_as_modrinth:
            jar_path, resolved = download_modrinth_mod(raw, download_dir, mc_version=mc_version)
            print(f"[Modrinth] Downloaded {resolved.filename} (v{resolved.version_number})")
            _add(jar_path)
            continue

        raise FileNotFoundError(f"Input path or Modrinth reference not found: {raw}")

    return jars


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="fabric-to-bedrock",
        description="Analyze Fabric .jar mods and convert assets/definitions for Geyser/Bedrock.",
    )
    subparsers = parser.add_subparsers(dest="command")

    analyze_p = subparsers.add_parser(
        "analyze",
        help="Analyze Fabric .jar/.mrpack files or Modrinth URLs (`modrinth:<slug>`)",
    )
    analyze_p.add_argument(
        "inputs",
        nargs="+",
        help="Fabric .jar files, mods directory, .mrpack, Modrinth URL, or modrinth:<slug>",
    )
    analyze_p.add_argument("--mc-version", default=None, help="Target Minecraft version for Modrinth downloads")
    analyze_p.add_argument(
        "--download-dir",
        type=Path,
        default=Path("./bedrock_output/modrinth_downloads"),
        help="Where to save downloaded Modrinth .jar files",
    )

    convert_p = subparsers.add_parser(
        "convert",
        help="Convert Fabric .jar/.mrpack/Modrinth mods to Bedrock packs",
    )
    convert_p.add_argument(
        "inputs",
        nargs="+",
        help="Fabric .jar files, mods directory, .mrpack, Modrinth URL, or modrinth:<slug>",
    )
    convert_p.add_argument(
        "-o",
        "--output",
        type=Path,
        default=Path("./bedrock_output"),
        help="Output directory (default: ./bedrock_output)",
    )
    convert_p.add_argument(
        "-m",
        "--mode",
        choices=[m.value for m in ConversionMode],
        default=ConversionMode.GEYSER_PACK.value,
        help="Conversion mode: 'geyser' (.mcpack + Geyser mappings) or 'mcaddon' (also includes basic BP)",
    )
    convert_p.add_argument(
        "-n",
        "--pack-name",
        default="FabricToBedrockPack",
        help="Output pack name (default: FabricToBedrockPack)",
    )
    convert_p.add_argument("--mc-version", default=None, help="Target Minecraft version for Modrinth downloads")

    modrinth_p = subparsers.add_parser("modrinth", help="Search, analyze, or convert directly from Modrinth")
    mr_sub = modrinth_p.add_subparsers(dest="mr_command", required=True)

    mr_search = mr_sub.add_parser("search", help="Search Fabric mods on Modrinth")
    mr_search.add_argument("query", help="Search query")
    mr_search.add_argument("--mc-version", default=None, help="Filter by Minecraft version (e.g. 1.21.1)")
    mr_search.add_argument("--limit", type=int, default=15, help="Max search results (default: 15)")

    mr_analyze = mr_sub.add_parser("analyze", help="Download and analyze Modrinth Fabric mods by slug/URL/.mrpack")
    mr_analyze.add_argument("mods", nargs="+", help="Modrinth slugs, project IDs, URLs, or .mrpack files")
    mr_analyze.add_argument("--mc-version", default=None, help="Target Minecraft version (e.g. 1.21.1)")
    mr_analyze.add_argument(
        "--download-dir",
        type=Path,
        default=Path("./bedrock_output/modrinth_downloads"),
        help="Where to store downloaded .jar files",
    )

    mr_convert = mr_sub.add_parser("convert", help="Download and convert Modrinth Fabric mods by slug/URL/.mrpack")
    mr_convert.add_argument("mods", nargs="+", help="Modrinth slugs, project IDs, URLs, or .mrpack files")
    mr_convert.add_argument("-o", "--output", type=Path, default=Path("./bedrock_output"))
    mr_convert.add_argument(
        "-m",
        "--mode",
        choices=[m.value for m in ConversionMode],
        default=ConversionMode.GEYSER_PACK.value,
    )
    mr_convert.add_argument("-n", "--pack-name", default="FabricToBedrockPack")
    mr_convert.add_argument("--mc-version", default=None, help="Target Minecraft version (e.g. 1.21.1)")

    subparsers.add_parser("gui", help="Launch the desktop GUI")
    return parser


def _print_analysis(jar_paths: list[Path]) -> int:
    for jp in jar_paths:
        try:
            a = analyze_fabric_jar(jp)
        except ValueError as exc:
            print(f"[SKIP] {jp.name}: {exc}", file=sys.stderr)
            continue
        print(f"{a.metadata.name} ({a.metadata.mod_id} v{a.metadata.version}) -> {a.findings.tier.value}")
        print(
            f"  env={a.metadata.environment}, classes={a.class_count}, "
            f"mixins=(client:{a.findings.client_mixins}, common:{a.findings.common_mixins}, server:{a.findings.server_mixins})"
        )
        print(
            f"  assets: textures={len(a.textures)}, items={len(a.item_models)}, "
            f"blocks={len(a.block_models)}, sounds={len(a.sound_files)}, recipes={len(a.recipe_files)}"
        )
        for w in a.findings.warnings:
            print(f"  WARNING: {w}")
    return 0


def _run_convert_jars(
    jar_paths: list[Path],
    output_dir: Path,
    mode: ConversionMode,
    pack_name: str,
) -> int:
    valid_jars: list[Path] = []
    for jp in jar_paths:
        try:
            analyze_fabric_jar(jp)
            valid_jars.append(jp)
        except ValueError as exc:
            print(f"[SKIP] {jp.name}: {exc}", file=sys.stderr)

    if not valid_jars:
        print("Error: None of the provided .jar files are valid Fabric mods.", file=sys.stderr)
        return 1

    result = convert_fabric_mods(
        jar_paths=valid_jars,
        output_dir=output_dir,
        mode=mode,
        pack_name=pack_name,
    )
    print(f"Done! Output written to: {result.output_dir.resolve()}")
    if result.mcpack_path:
        print(f"  Resource Pack (.mcpack): {result.mcpack_path}")
    if result.mcaddon_path:
        print(f"  Standalone Addon (.mcaddon): {result.mcaddon_path}")
    if result.geyser_mappings_dir:
        print(f"  Geyser Mappings: {result.geyser_mappings_dir}")
    if result.report_markdown_path:
        print(f"  Report: {result.report_markdown_path}")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)

    if args.command is None or args.command == "gui":
        from .gui import launch_gui

        launch_gui()
        return 0

    if args.command == "modrinth":
        if args.mr_command == "search":
            try:
                hits = search_modrinth_fabric(args.query, mc_version=args.mc_version, limit=args.limit)
            except RuntimeError as exc:
                print(f"Error: {exc}", file=sys.stderr)
                return 1
            if not hits:
                print("No Fabric mods matched your query.")
                return 0
            for h in hits:
                print(
                    f"{h.slug:<28} | {h.title} | downloads={h.downloads:,} "
                    f"| client={h.client_side} server={h.server_side}"
                )
                if h.description:
                    print(f"  {h.description}")
            return 0

        dl_dir = args.download_dir if args.mr_command == "analyze" else (args.output / "modrinth_downloads")
        try:
            jar_paths = resolve_input_sources(
                args.mods,
                download_dir=dl_dir,
                mc_version=args.mc_version,
                treat_bare_as_modrinth=True,
            )
        except (FileNotFoundError, RuntimeError, ValueError) as exc:
            print(f"Error: {exc}", file=sys.stderr)
            return 1

        if not jar_paths:
            print("Error: No .jar files resolved.", file=sys.stderr)
            return 1

        if args.mr_command == "analyze":
            return _print_analysis(jar_paths)
        return _run_convert_jars(
            jar_paths,
            output_dir=args.output,
            mode=ConversionMode(args.mode),
            pack_name=args.pack_name,
        )

    dl_dir = args.download_dir if args.command == "analyze" else (args.output / "modrinth_downloads")
    try:
        jar_paths = resolve_input_sources(
            args.inputs,
            download_dir=dl_dir,
            mc_version=args.mc_version,
            treat_bare_as_modrinth=False,
        )
    except (FileNotFoundError, RuntimeError, ValueError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1

    if not jar_paths:
        print("Error: No .jar files found in the provided inputs.", file=sys.stderr)
        return 1

    if args.command == "analyze":
        return _print_analysis(jar_paths)

    if args.command == "convert":
        return _run_convert_jars(
            jar_paths,
            output_dir=args.output,
            mode=ConversionMode(args.mode),
            pack_name=args.pack_name,
        )

    return 1


if __name__ == "__main__":
    raise SystemExit(main())
