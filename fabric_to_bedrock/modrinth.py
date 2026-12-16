"""Modrinth v2 API client and .mrpack downloader for Fabric mods."""

from __future__ import annotations

import hashlib
import json
import urllib.error
import urllib.parse
import urllib.request
import zipfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

MODRINTH_API_BASE = "https://api.modrinth.com/v2"
USER_AGENT = "fabric-to-bedrock/0.1.0 (local-tool)"


@dataclass
class ModrinthSearchHit:
    project_id: str
    slug: str
    title: str
    description: str
    downloads: int
    client_side: str
    server_side: str
    versions: list[str] = field(default_factory=list)
    categories: list[str] = field(default_factory=list)


@dataclass
class ModrinthResolvedFile:
    project_slug: str
    version_id: str
    version_number: str
    filename: str
    url: str
    sha512: str | None = None
    sha1: str | None = None
    game_versions: list[str] = field(default_factory=list)


def _http_get_json(url: str, timeout: float = 20.0) -> Any:
    req = urllib.request.Request(
        url,
        headers={"User-Agent": USER_AGENT, "Accept": "application/json"},
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8", errors="replace")
            return json.loads(raw)
    except urllib.error.HTTPError as exc:
        body = exc.read().decode("utf-8", errors="replace") if exc.fp else ""
        raise RuntimeError(f"Modrinth API HTTP {exc.code} for {url}: {body[:200]}") from exc
    except urllib.error.URLError as exc:
        raise RuntimeError(f"Network error contacting Modrinth ({url}): {exc.reason}") from exc


def _download_url(
    url: str,
    dest_path: Path,
    expected_sha512: str | None = None,
    expected_sha1: str | None = None,
    timeout: float = 60.0,
) -> Path:
    dest_path.parent.mkdir(parents=True, exist_ok=True)

    # Reuse valid cached download if hash matches
    if dest_path.exists() and (expected_sha512 or expected_sha1):
        if _verify_hashes(dest_path.read_bytes(), expected_sha512, expected_sha1, raise_on_mismatch=False):
            return dest_path

    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            data = resp.read()
    except urllib.error.HTTPError as exc:
        raise RuntimeError(f"Failed downloading {url}: HTTP {exc.code}") from exc
    except urllib.error.URLError as exc:
        raise RuntimeError(f"Network error downloading {url}: {exc.reason}") from exc

    _verify_hashes(data, expected_sha512, expected_sha1, raise_on_mismatch=True)
    dest_path.write_bytes(data)
    return dest_path


def _verify_hashes(
    data: bytes,
    expected_sha512: str | None,
    expected_sha1: str | None,
    raise_on_mismatch: bool,
) -> bool:
    if expected_sha512:
        actual = hashlib.sha512(data).hexdigest().lower()
        if actual != expected_sha512.lower():
            if raise_on_mismatch:
                raise RuntimeError(f"SHA-512 mismatch: expected {expected_sha512}, got {actual}")
            return False
    if expected_sha1:
        actual = hashlib.sha1(data).hexdigest().lower()
        if actual != expected_sha1.lower():
            if raise_on_mismatch:
                raise RuntimeError(f"SHA-1 mismatch: expected {expected_sha1}, got {actual}")
            return False
    return True


def parse_modrinth_ref(ref: str) -> tuple[str, str | None] | None:
    """Parse a Modrinth URL or `modrinth:<slug>[@version]` reference into `(slug_or_id, version_hint)`."""
    text = ref.strip()
    if text.lower().startswith("modrinth:"):
        rest = text.split(":", 1)[1].strip()
        if not rest:
            return None
        if "@" in rest:
            slug, ver = rest.split("@", 1)
            return slug.strip(), ver.strip() or None
        return rest, None

    parsed = urllib.parse.urlparse(text)
    if parsed.scheme in ("http", "https") and parsed.netloc.lower() in (
        "modrinth.com",
        "www.modrinth.com",
    ):
        parts = [p for p in parsed.path.split("/") if p]
        # e.g. /mod/<slug> or /mod/<slug>/version/<ver>
        if len(parts) >= 2 and parts[0] in ("mod", "project", "plugin", "modpack"):
            slug = parts[1]
            version_hint = parts[3] if len(parts) >= 4 and parts[2] in ("version", "versions") else None
            return slug, version_hint
    return None


def search_modrinth_fabric(
    query: str,
    mc_version: str | None = None,
    limit: int = 20,
) -> list[ModrinthSearchHit]:
    """Search Modrinth for Fabric mods matching `query`."""
    facets: list[list[str]] = [["categories:fabric"], ["project_type:mod"]]
    if mc_version and mc_version.strip():
        facets.append([f"versions:{mc_version.strip()}"])

    params = urllib.parse.urlencode(
        {
            "query": query.strip(),
            "facets": json.dumps(facets, separators=(",", ":")),
            "limit": max(1, min(limit, 50)),
        }
    )
    payload = _http_get_json(f"{MODRINTH_API_BASE}/search?{params}")
    hits: list[ModrinthSearchHit] = []
    for item in payload.get("hits", []) or []:
        hits.append(
            ModrinthSearchHit(
                project_id=str(item.get("project_id", "")),
                slug=str(item.get("slug", "")),
                title=str(item.get("title") or item.get("slug") or ""),
                description=str(item.get("description") or ""),
                downloads=int(item.get("downloads") or 0),
                client_side=str(item.get("client_side") or "unknown"),
                server_side=str(item.get("server_side") or "unknown"),
                versions=list(item.get("versions") or []),
                categories=list(item.get("categories") or []),
            )
        )
    return hits


def resolve_fabric_version(
    project_id_or_slug: str,
    mc_version: str | None = None,
    version_hint: str | None = None,
) -> ModrinthResolvedFile:
    """Resolve the best matching Fabric .jar download for a Modrinth project."""
    encoded_proj = urllib.parse.quote(project_id_or_slug.strip(), safe="")
    query_params: dict[str, str] = {"loaders": json.dumps(["fabric"])}
    if mc_version and mc_version.strip() and not version_hint:
        query_params["game_versions"] = json.dumps([mc_version.strip()])

    url = f"{MODRINTH_API_BASE}/project/{encoded_proj}/version?{urllib.parse.urlencode(query_params)}"
    versions = _http_get_json(url)
    if not isinstance(versions, list) or not versions:
        raise RuntimeError(
            f"No Fabric versions found on Modrinth for '{project_id_or_slug}'"
            + (f" (MC {mc_version})" if mc_version else "")
            + "."
        )

    chosen: dict[str, Any] | None = None
    if version_hint:
        for v in versions:
            if v.get("id") == version_hint or v.get("version_number") == version_hint:
                chosen = v
                break
        if chosen is None:
            raise RuntimeError(
                f"Fabric version '{version_hint}' not found on Modrinth for '{project_id_or_slug}'."
            )
    else:
        # Prefer stable 'release' builds over beta/alpha
        releases = [v for v in versions if v.get("version_type") == "release"]
        chosen = releases[0] if releases else versions[0]

    files = chosen.get("files") or []
    jar_files = [f for f in files if str(f.get("filename", "")).lower().endswith(".jar")]
    if not jar_files:
        raise RuntimeError(
            f"Modrinth version '{chosen.get('version_number')}' for '{project_id_or_slug}' has no .jar file."
        )

    primary_jars = [f for f in jar_files if f.get("primary")]
    picked = primary_jars[0] if primary_jars else jar_files[0]
    hashes = picked.get("hashes") or {}

    return ModrinthResolvedFile(
        project_slug=project_id_or_slug,
        version_id=str(chosen.get("id", "")),
        version_number=str(chosen.get("version_number", "")),
        filename=Path(str(picked["filename"])).name,
        url=str(picked["url"]),
        sha512=hashes.get("sha512"),
        sha1=hashes.get("sha1"),
        game_versions=list(chosen.get("game_versions") or []),
    )


def download_modrinth_file(resolved: ModrinthResolvedFile, dest_dir: Path) -> Path:
    """Download a resolved Modrinth Fabric .jar into `dest_dir` with hash verification."""
    safe_name = Path(resolved.filename).name
    return _download_url(
        url=resolved.url,
        dest_path=Path(dest_dir) / safe_name,
        expected_sha512=resolved.sha512,
        expected_sha1=resolved.sha1,
    )


def download_modrinth_mod(
    ref_or_slug: str,
    dest_dir: Path,
    mc_version: str | None = None,
) -> tuple[Path, ModrinthResolvedFile]:
    """Resolve and download a Fabric mod from a Modrinth URL, `modrinth:<slug>`, or slug/ID."""
    parsed = parse_modrinth_ref(ref_or_slug)
    slug, ver_hint = parsed if parsed else (ref_or_slug.strip(), None)
    resolved = resolve_fabric_version(slug, mc_version=mc_version, version_hint=ver_hint)
    jar_path = download_modrinth_file(resolved, dest_dir)
    return jar_path, resolved


def download_from_mrpack(
    mrpack_path: Path,
    dest_dir: Path,
    include_client_only: bool = True,
) -> list[Path]:
    """Read a Modrinth `.mrpack` modpack and download its `.jar` mods into `dest_dir`."""
    mrpack_path = Path(mrpack_path)
    with zipfile.ZipFile(mrpack_path, "r") as zf:
        if "modrinth.index.json" not in zf.namelist():
            raise ValueError(f"'{mrpack_path.name}' is missing modrinth.index.json.")
        index = json.loads(zf.read("modrinth.index.json").decode("utf-8", errors="replace"))

    downloaded: list[Path] = []
    dest_dir = Path(dest_dir)
    for entry in index.get("files", []) or []:
        rel_path = str(entry.get("path", ""))
        if not rel_path.lower().endswith(".jar"):
            continue
        env = entry.get("env") or {}
        if not include_client_only and env.get("server") == "unsupported":
            continue
        urls = entry.get("downloads") or []
        http_urls = [u for u in urls if isinstance(u, str) and u.startswith(("http://", "https://"))]
        if not http_urls:
            continue
        hashes = entry.get("hashes") or {}
        safe_name = Path(rel_path).name
        jar_path = _download_url(
            url=http_urls[0],
            dest_path=dest_dir / safe_name,
            expected_sha512=hashes.get("sha512"),
            expected_sha1=hashes.get("sha1"),
        )
        downloaded.append(jar_path)

    return downloaded
