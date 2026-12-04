"""CLI and helpers to safely add, update, toggle, or remove routes in config.toml."""

from __future__ import annotations

import argparse
from dataclasses import asdict
import json
from pathlib import Path
import re
import sys
import tomllib

from src.config import ConfigError, _validate_iata, load_config
from src.models import DestinationConfig

_DEST_HEADER_RE = re.compile(r"^[ \t]*\[\[destinations\]\][ \t]*(?:#.*)?$")
_TABLE_HEADER_RE = re.compile(r"^[ \t]*\[(?!\[)[^\]]+\][ \t]*(?:#.*)?$")


def _escape_toml_string(value: str) -> str:
    return (
        str(value)
        .replace("\\", "\\\\")
        .replace('"', '\\"')
        .replace("\r", " ")
        .replace("\n", " ")
    )


def format_destinations_toml(
    destinations: list[DestinationConfig],
    default_origin: str,
) -> str:
    """Format DestinationConfig items into clean TOML [[destinations]] blocks."""
    default_origin_clean = default_origin.strip().upper()
    blocks: list[str] = []
    for dest in destinations:
        lines = ["[[destinations]]"]
        if dest.origin and dest.origin.strip().upper() != default_origin_clean:
            lines.append(f'origin = "{_escape_toml_string(dest.origin.strip().upper())}"')
        lines.append(f'code = "{_escape_toml_string(dest.code.strip().upper())}"')
        lines.append(f'name = "{_escape_toml_string(dest.name)}"')
        lines.append(f'region = "{_escape_toml_string(dest.region or "其他")}"')
        lines.append(f"enabled = {'true' if dest.enabled else 'false'}")
        if dest.min_sane_price is not None:
            lines.append(f"min_sane_price = {int(dest.min_sane_price)}")
        blocks.append("\n".join(lines))
    return "\n\n".join(blocks)


def replace_destinations_section(
    raw_toml: str,
    destinations: list[DestinationConfig],
    default_origin: str,
) -> str:
    """Replace only the [[destinations]] blocks in config.toml while keeping all other sections."""
    newline = "\r\n" if "\r\n" in raw_toml else "\n"
    lines = raw_toml.splitlines()

    first_dest_idx: int | None = None
    for idx, line in enumerate(lines):
        if _DEST_HEADER_RE.match(line):
            first_dest_idx = idx
            break

    formatted_blocks = format_destinations_toml(destinations, default_origin=default_origin)

    if first_dest_idx is None:
        prefix = raw_toml.rstrip()
        combined = f"{prefix}\n\n{formatted_blocks}\n" if prefix else f"{formatted_blocks}\n"
        return combined.replace("\n", newline)

    # Preserve any non-destination [table] sections that may appear after [[destinations]].
    suffix_start_idx: int | None = None
    for idx in range(first_dest_idx + 1, len(lines)):
        if _TABLE_HEADER_RE.match(lines[idx]):
            suffix_start_idx = idx
            break

    prefix_lines = lines[:first_dest_idx]
    while prefix_lines and prefix_lines[-1].strip() == "":
        prefix_lines.pop()

    parts: list[str] = []
    if prefix_lines:
        parts.append("\n".join(prefix_lines))
    parts.append(formatted_blocks)
    if suffix_start_idx is not None:
        suffix_text = "\n".join(lines[suffix_start_idx:]).strip()
        if suffix_text:
            parts.append(suffix_text)

    result = "\n\n".join(parts) + "\n"
    return result.replace("\n", newline)


def _effective_origin(dest: DestinationConfig, default_origin: str) -> str:
    return (dest.origin or default_origin).strip().upper()


def _write_and_validate(
    config_path: Path,
    destinations: list[DestinationConfig],
    default_origin: str,
) -> None:
    if not any(d.enabled for d in destinations):
        raise ConfigError("At least one destination in config.toml must remain enabled = true")

    raw_toml = config_path.read_text(encoding="utf-8")
    updated_toml = replace_destinations_section(
        raw_toml,
        destinations=destinations,
        default_origin=default_origin,
    )
    # Validate syntax before touching disk.
    tomllib.loads(updated_toml)
    config_path.write_text(updated_toml, encoding="utf-8")
    # Re-validate full application config.
    load_config(config_path)


def add_or_update_route(
    config_path: str | Path,
    destination: str,
    name: str = "",
    origin: str | None = None,
    region: str = "自訂",
    enabled: bool = True,
    min_sane_price: int | None = None,
) -> tuple[str, DestinationConfig]:
    """Add a custom route or update an existing route with the same (origin, destination)."""
    path = Path(config_path)
    cfg = load_config(path)
    default_origin = cfg.search.origin

    dest_code = _validate_iata(destination, "destination")
    parsed_origin = _validate_iata(origin, "origin") if origin and origin.strip() else default_origin
    if parsed_origin == dest_code:
        raise ConfigError(f"origin and destination cannot be identical ({parsed_origin})")

    if min_sane_price is not None and int(min_sane_price) < 1:
        raise ConfigError("min_sane_price must be >= 1")

    stored_origin = None if parsed_origin == default_origin else parsed_origin
    clean_name = name.strip()
    clean_region = region.strip() or "自訂"

    destinations = list(cfg.destinations)
    for idx, existing in enumerate(destinations):
        if _effective_origin(existing, default_origin) == parsed_origin and existing.code == dest_code:
            updated = DestinationConfig(
                code=dest_code,
                name=clean_name or existing.name,
                enabled=enabled,
                origin=stored_origin,
                min_sane_price=int(min_sane_price) if min_sane_price is not None else existing.min_sane_price,
                region=clean_region if region.strip() else existing.region,
            )
            destinations[idx] = updated
            _write_and_validate(path, destinations, default_origin)
            return "updated", updated

    fallback_name = f"{parsed_origin} → {dest_code}" if stored_origin else dest_code
    created = DestinationConfig(
        code=dest_code,
        name=clean_name or fallback_name,
        enabled=enabled,
        origin=stored_origin,
        min_sane_price=int(min_sane_price) if min_sane_price is not None else None,
        region=clean_region,
    )
    destinations.append(created)
    _write_and_validate(path, destinations, default_origin)
    return "added", created


def remove_route(
    config_path: str | Path,
    destination: str,
    origin: str | None = None,
) -> DestinationConfig:
    """Remove a configured route matching (origin, destination)."""
    path = Path(config_path)
    cfg = load_config(path)
    default_origin = cfg.search.origin

    dest_code = _validate_iata(destination, "destination")
    target_origin = _validate_iata(origin, "origin") if origin and origin.strip() else default_origin

    removed: DestinationConfig | None = None
    remaining: list[DestinationConfig] = []
    for item in cfg.destinations:
        if (
            removed is None
            and _effective_origin(item, default_origin) == target_origin
            and item.code == dest_code
        ):
            removed = item
        else:
            remaining.append(item)

    if removed is None:
        raise ConfigError(f"Route {target_origin}-{dest_code} not found in {path}")

    _write_and_validate(path, remaining, default_origin)
    return removed


def set_route_enabled(
    config_path: str | Path,
    destination: str,
    enabled: bool,
    origin: str | None = None,
) -> DestinationConfig:
    """Enable or disable an existing route matching (origin, destination)."""
    path = Path(config_path)
    cfg = load_config(path)
    default_origin = cfg.search.origin

    dest_code = _validate_iata(destination, "destination")
    target_origin = _validate_iata(origin, "origin") if origin and origin.strip() else default_origin

    updated_item: DestinationConfig | None = None
    destinations = list(cfg.destinations)
    for idx, item in enumerate(destinations):
        if _effective_origin(item, default_origin) == target_origin and item.code == dest_code:
            updated_item = DestinationConfig(
                code=item.code,
                name=item.name,
                enabled=enabled,
                origin=item.origin,
                min_sane_price=item.min_sane_price,
                region=item.region,
            )
            destinations[idx] = updated_item
            break

    if updated_item is None:
        raise ConfigError(f"Route {target_origin}-{dest_code} not found in {path}")

    _write_and_validate(path, destinations, default_origin)
    return updated_item


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Manage custom flight routes in config.toml.")
    parser.add_argument("--config", default="config.toml", help="Path to config.toml")

    sub = parser.add_subparsers(dest="command", required=True)

    p_list = sub.add_parser("list", help="List all configured routes")
    p_list.add_argument("--json", action="store_true", dest="as_json", help="Output as JSON")

    p_add = sub.add_parser("add", help="Add or update a custom route")
    p_add.add_argument("--origin", default="", help="3-letter origin IATA code (default: search.origin)")
    p_add.add_argument("--destination", "--code", required=True, dest="destination", help="3-letter destination IATA code")
    p_add.add_argument("--name", default="", help="Display name for the route")
    p_add.add_argument("--region", default="自訂", help="Region tag (e.g. 日韓熱門, 歐洲, 自訂)")
    p_add.add_argument("--min-sane-price", default="", help="Optional per-route minimum valid fare")
    p_add.add_argument("--disabled", action="store_true", help="Add the route as disabled")

    for cmd in ("remove", "enable", "disable"):
        p_cmd = sub.add_parser(cmd, help=f"{cmd.capitalize()} an existing route")
        p_cmd.add_argument("--origin", default="", help="3-letter origin IATA code (default: search.origin)")
        p_cmd.add_argument("--destination", "--code", required=True, dest="destination", help="3-letter destination IATA code")

    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    config_path = Path(args.config)

    try:
        if args.command == "list":
            cfg = load_config(config_path)
            items = [
                {
                    "route_id": f"{_effective_origin(d, cfg.search.origin)}-{d.code}",
                    "origin": _effective_origin(d, cfg.search.origin),
                    "destination": d.code,
                    "name": d.name,
                    "region": d.region,
                    "enabled": d.enabled,
                    "min_sane_price": d.min_sane_price,
                }
                for d in cfg.destinations
            ]
            if args.as_json:
                print(json.dumps(items, ensure_ascii=False, indent=2))
            else:
                for item in items:
                    status = "ON " if item["enabled"] else "OFF"
                    print(f"[{status}] {item['origin']} -> {item['destination']} | {item['name']} ({item['region']})")
            return 0

        if args.command == "add":
            raw_min = str(args.min_sane_price).strip()
            min_price = int(raw_min) if raw_min else None
            action_taken, route = add_or_update_route(
                config_path=config_path,
                destination=args.destination,
                name=args.name,
                origin=args.origin or None,
                region=args.region,
                enabled=not args.disabled,
                min_sane_price=min_price,
            )
            cfg = load_config(config_path)
            eff_origin = _effective_origin(route, cfg.search.origin)
            print(f"Successfully {action_taken} route {eff_origin} -> {route.code} ({route.name}).")
            return 0

        if args.command == "remove":
            removed = remove_route(
                config_path=config_path,
                destination=args.destination,
                origin=args.origin or None,
            )
            cfg = load_config(config_path)
            eff_origin = _effective_origin(removed, cfg.search.origin)
            print(f"Successfully removed route {eff_origin} -> {removed.code} ({removed.name}).")
            return 0

        if args.command in ("enable", "disable"):
            enabled_flag = args.command == "enable"
            updated = set_route_enabled(
                config_path=config_path,
                destination=args.destination,
                enabled=enabled_flag,
                origin=args.origin or None,
            )
            cfg = load_config(config_path)
            eff_origin = _effective_origin(updated, cfg.search.origin)
            state_label = "enabled" if enabled_flag else "disabled"
            print(f"Successfully {state_label} route {eff_origin} -> {updated.code} ({updated.name}).")
            return 0
    except (ConfigError, ValueError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1

    return 1


if __name__ == "__main__":
    sys.exit(main())
