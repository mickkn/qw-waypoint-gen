"""Convert loaded waypoint graphs between KTX and Frogbot formats."""

from __future__ import annotations

import re
from collections import Counter
from decimal import Decimal
from typing import Any

from qw_waypoint_gen.exporters.frogbot_qc import quakecify_map_name
from qw_waypoint_gen.nav.markers import FROGBOT_MAX_MARKERS, KTX_MAX_MARKERS

_MARKER_BITS = {"u": 1, "6": 8, "b": 16, "f": 32, "t": 64, "e": 128}
_PATH_BITS = {"w": 2, "6": 256, "r": 512, "j": 1024, "v": 2048}


class ConversionError(ValueError):
    """The waypoint graph cannot be converted safely."""


class ConversionLoss(ConversionError):
    """Conversion requires explicit approval of information loss."""

    def __init__(self, warnings: list[str]) -> None:
        self.warnings = warnings
        super().__init__("Conversion would lose information:\n" + "\n".join(f"- {warning}" for warning in warnings))


def _qc_number(value: float) -> str:
    """Render a finite number without scientific notation for QuakeC."""
    return format(Decimal(str(value)), "f")


def convert_waypoints(
    data: dict[str, Any], map_name: str, target: str, *, allow_lossy: bool = False
) -> tuple[str, list[str]]:
    """Render a loaded graph in the other format, reporting any discarded settings."""
    source = data["format"]
    if target not in ("ktx", "frogbot") or source not in ("ktx", "frogbot", "fbca") or target == source:
        raise ConversionError("Choose the other waypoint format as the conversion target")
    markers = data["markers"]
    limit = KTX_MAX_MARKERS if target == "ktx" else FROGBOT_MAX_MARKERS
    if len(markers) > limit:
        raise ConversionError(f"{target} supports at most {limit} markers; this route has {len(markers)}")
    if target == "ktx":
        zone_sizes = Counter(marker["zone"] for marker in markers if marker["zone"])
        for zone, size in sorted(zone_sizes.items()):
            if size > 32:
                raise ConversionError(f"KTX zone {zone} supports at most 32 markers; this route has {size}")
    qc_name = quakecify_map_name(map_name.lower())
    if target == "frogbot" and not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", f"map_{qc_name}", flags=re.ASCII):
        raise ConversionError("Map name cannot be represented as a QuakeC function name")

    warnings = list(data.get("compatibility_warnings", []))
    warnings.extend(f"Unsupported source command: {item}" for item in data["ignored_commands"])
    if target == "frogbot" and data.get("death_height") is not None:
        warnings.append("KTX map death height cannot be represented in Frogbot")
    for marker in markers:
        index = marker["index"]
        if not 0 <= marker["zone"] <= 24 or not 0 <= marker["goal"] <= 24:
            raise ConversionError(f"Marker {index} has a zone or goal outside the supported range 0-24")
        if target == "frogbot" and source == "ktx":
            if "n" in marker["flags"]:
                warnings.append(f"Marker {index}: KTX no-touch flag cannot be represented in Frogbot")
            if "view_offset" in marker:
                warnings.append(f"Marker {index}: KTX view offset cannot be represented in Frogbot")
            source_aims: set[tuple[float, float] | None] = set()
            for path in marker["paths"]:
                slot = path["slot"]
                if "a" in path["flags"] or path.get("angle_hint", 0):
                    warnings.append(f"Marker {index} path {slot}: KTX angle hint cannot be represented in Frogbot")
                aim = path.get("rocket_jump")
                if aim and aim[2]:
                    warnings.append(f"Marker {index} path {slot}: KTX rocket-jump delay cannot be represented")
                if aim and "r" not in path["flags"]:
                    warnings.append(f"Marker {index} path {slot}: rocket-jump metadata on a non-rocket path is lost")
                if "r" in path["flags"]:
                    if aim is None or aim[1] <= 0:
                        warnings.append(f"Marker {index} path {slot}: dynamic KTX rocket aim cannot be represented")
                        source_aims.add(None)
                    else:
                        pitch = aim[0] if aim[0] > 0 else 78.25
                        if pitch > 78.75:
                            warnings.append(f"Marker {index} path {slot}: Frogbot clamps rocket pitch to 78.75")
                        source_aims.add((pitch, (aim[1] + 180) % 360 - 180))
            if len(source_aims) > 1:
                warnings.append(f"Marker {index}: Frogbot cannot store different rocket aims for each path")
        elif target == "ktx":
            if "view_offset" in marker:
                warnings.append(f"Marker {index}: Frogbot view offset conversion to KTX is not supported")
            unknown_type = marker.get("type_bits", 0) & ~sum(_MARKER_BITS.values())
            if unknown_type:
                warnings.append(f"Marker {index}: Frogbot type bits {unknown_type} cannot be represented in KTX")
            if "rj_angles" in marker and not any("r" in path["flags"] for path in marker["paths"]):
                warnings.append(f"Marker {index}: Frogbot rocket aim without a rocket path cannot be represented")
            for path in marker["paths"]:
                slot = path["slot"]
                unknown = path.get("description_bits", 0) & ~sum(_PATH_BITS.values())
                if unknown:
                    warnings.append(f"Marker {index} path {slot}: Frogbot description bits {unknown} cannot be represented")
                if "r" in path["flags"] and "rocket_jump" not in path:
                    warnings.append(f"Marker {index} path {slot}: Frogbot default rocket aim may differ in KTX")
                elif "r" in path["flags"]:
                    pitch, yaw, _ = path["rocket_jump"]
                    if pitch <= 0:
                        warnings.append(f"Marker {index} path {slot}: KTX cannot use nonpositive rocket pitch")
                    if pitch > 78.75:
                        warnings.append(f"Marker {index} path {slot}: Frogbot clamps rocket pitch to 78.75")
                    if pitch == 0 and yaw == 0:
                        warnings.append(f"Marker {index} path {slot}: zero Frogbot rocket aim uses the default")
    if warnings and not allow_lossy:
        raise ConversionLoss(warnings)

    if target == "ktx":
        lines = [f"// Converted by qw-waypoint-gen for {map_name}"]
        for marker in markers:
            if marker["custom"]:
                lines.append("CreateMarker " + " ".join(str(value) for value in marker["position"]))
        for marker in markers:
            index = marker["index"]
            if marker["zone"]:
                lines.append(f"SetZone {index} {marker['zone']}")
            if marker["goal"]:
                lines.append(f"SetGoal {index} {marker['goal']}")
            flags = "".join(flag for flag in marker["flags"] if flag in _MARKER_BITS)
            if flags:
                lines.append(f"SetMarkerFlag {index} {flags}")
            for path in marker["paths"]:
                slot = path["slot"]
                lines.append(f"SetMarkerPath {index} {slot} {path['to']}")
                flags = "".join(flag for flag in path["flags"] if flag in _PATH_BITS)
                if flags:
                    lines.append(f"SetMarkerPathFlags {index} {slot} {flags}")
                if "r" in flags and "rocket_jump" in path:
                    pitch, yaw, _ = path["rocket_jump"]
                    if pitch != 0 or yaw != 0:
                        ktx_yaw = yaw % 360 or 360.0
                        lines.append(f"SetRocketJumpPathFields {index} {slot} {min(pitch, 78.75)} {ktx_yaw} 0")
    else:
        entity_count = sum(not marker["custom"] for marker in markers)
        lines = [f"// Converted by qw-waypoint-gen for {map_name}", f"void() map_{qc_name} =",
                 "{", f"custom_marker_start={entity_count + 1};"]
        for marker in markers:
            if marker["custom"]:
                lines.append("N(" + ",".join(str(value) for value in marker["position"]) + ");")
        lines.append("LSQ();")
        for marker in markers:
            index = marker["index"]
            if marker["zone"]:
                lines.append(f"Z{marker['zone']}(m{index});")
            if marker["goal"]:
                lines.append(f"G{marker['goal']}(m{index});")
            bits = (marker.get("type_bits", 0) if source == "fbca" else
                    sum(bit for flag, bit in _MARKER_BITS.items() if flag in marker["flags"]))
            if bits:
                lines.append(f"m{index}.T={bits};")
            if source == "fbca" and "view_offset" in marker:
                lines.append(f"m{index}.view_ofs_z={_qc_number(marker['view_offset'])};")
            aims: set[tuple[float, float] | None] = set()
            for path in marker["paths"]:
                slot = path["slot"]
                lines.append(f"m{index}.P{slot}=m{path['to']};")
                bits = (path.get("description_bits", 0) if source == "fbca" else
                        sum(bit for flag, bit in _PATH_BITS.items() if flag in path["flags"]))
                if bits:
                    lines.append(f"m{index}.D{slot}={bits};")
                if source == "ktx" and "r" in path["flags"]:
                    aim = path.get("rocket_jump")
                    if aim and aim[1] > 0:
                        pitch = aim[0] if aim[0] > 0 else 78.25
                        aims.add((pitch, (aim[1] + 180) % 360 - 180))
                    else:
                        aims.add(None)
            if source == "fbca" and "rj_angles" in marker:
                pitch, yaw = marker["rj_angles"]
                lines.append(f"m{index}.rj_angles='{_qc_number(pitch)} {_qc_number(yaw)} 0';")
            elif len(aims) == 1:
                aim = next(iter(aims))
                if aim is not None:
                    pitch, yaw = aim
                    lines.append(f"m{index}.rj_angles='{_qc_number(pitch)} {_qc_number(yaw)} 0';")
        lines.append("};")
    return "\n".join(lines) + "\n", warnings
