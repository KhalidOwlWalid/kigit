"""Checks after assembly: the generic ones kigit makes from the design.

The plan comes from the BOM page's board data (`kigit --json REV..REV`: the
PCB's pads with their nets and pad numbers, and the schematic's parts and
nets). Three sections, in the order you'd do them at the bench:

- look:  parts that are easy to get wrong: polarised ones (pin 1, the
         cathode, +) and fine-pitch ones (bridges). The pad to look at is
         given, so the page can mark it.
- short: each power rail to ground, power off, with where to probe
         (test points first, else the easiest pads). Below SHORT_OHMS is a
         problem.
- volt:  each rail powered, with the voltage its name says (+3V3, 5V,
         VBUS...) +/- TOLERANCE; a rail whose name says nothing is just
         recorded.

Each check has an id ("look:U1", "short:+3V3", "volt:+3V3") so results stay
with it when the design changes. Results are per board, in the board's file
(builds.py, "checks": {id: {status, value, time}}).
"""
from __future__ import annotations

import math
import re
from functools import lru_cache
from pathlib import Path

SHORT_OHMS = 10.0      # rail to ground below this, power off: a short
TOLERANCE = 0.05       # a rail's voltage, either way
FINE_PITCH = 0.65      # mm between pad centres: look for bridges

_GROUND = re.compile(r"^(A|D|P|S|C)?GND\w*$|^GND[A-Z]?\w*$|^V?SS[A-Z]?$|^0V$|^EARTH$|^(CHASSIS|SHIELD)$", re.I)
_RAIL = re.compile(r"^V(CC|DD|BUS|BAT|IN|SYS|IO|CORE|USB|MOT|PP|LOGIC|DDA|DDIO|CCA|REF|OUT)\w*$|^PWR\w*$", re.I)
# A name that is nothing but a rail: +5V, 3V3, 5V0, +3.3VA, VBUS, VCC, VDDA.
_CLEAN_RAIL = re.compile(r"^[+-]?\d+(\.\d+)?V\d*[A-Z]?$|^[+-]?V(CC|DD|BUS|BAT|IN|SYS|IO|CORE|USB|MOT|PP|LOGIC|DDA|DDIO|CCA)"
                         r"[A-Z0-9]?$", re.I)
_DIODE_PIN = {"K", "KATHODE", "CATHODE", "C"}


def short_name(net: str) -> str:
    """A net's name without its sheet path (/power/+3V3 -> +3V3)."""
    return net.rstrip("/").rsplit("/", 1)[-1]


def is_ground(net: str) -> bool:
    return bool(_GROUND.match(short_name(net)))


# Words that say a net isn't at the voltage in its name: a regulator's
# input, switch node, feedback, enable... (3V3_VIN, 5V_SW, 5V_FB).
_NOT_AT = re.compile(r"(^|_)(V?IN|SW|LX|PH|PHASE|FB|EN|BOOT|BST|SS|PG|PGOOD|SNS|SENSE|ILIM|COMP|MODE|FSW)(_|$)", re.I)


def expected_volts(net: str) -> float | None:
    """The voltage a rail's name says: +3V3, 3.3V, +1V8, VCC_3V3, -5V, 12V0;
    VBUS and VUSB are 5 V. None when the name doesn't say, or says it's
    something else (3V3_VIN: the 3.3 V regulator's input)."""
    n = short_name(net)
    if _NOT_AT.search(n):
        return None
    sign = -1.0 if n.startswith("-") else 1.0
    m = (re.match(r"^[+-]?(\d+)V(\d+)", n, re.I) or re.match(r"^[+-]?(\d+(?:\.\d+)?)V(?![A-Z]{2})", n, re.I)
         or re.search(r"(?:^|_)[+-]?(\d+)V(\d+)(?:_|$)", n, re.I) or re.search(r"(?:^|_)(\d+(?:\.\d+)?)V(?:_|$)", n, re.I))
    if m:
        whole, frac = m.group(1), (m.group(2) if m.lastindex and m.lastindex >= 2 else "") or ""
        v = float(f"{whole}.{frac}") if frac else float(whole)
        return sign * v if 0 < v <= 1000 else None
    if re.match(r"^V(BUS|USB)\b", n, re.I):
        return 5.0
    return None


def is_rail(net: str, powered: bool = True) -> bool:
    """A power rail: a name that looks like one (not ground, not an unnamed
    net), and either a part's power pin on it (powered) or a name that is
    nothing but a rail. So SPI_CLK_3V3 (a signal at 3.3 V) and a regulator's
    5V_EN or 5V_FB aren't rails; +5V, VBUS and 3V3_SYS (with power pins) are."""
    n = short_name(net)
    if not n or n.startswith(("Net-(", "unconnected-")) or is_ground(net):
        return False
    if not _RAIL.match(n) and not re.search(r"\d(\.\d+)?V|\dV\d", n, re.I):
        return False
    return powered or bool(_CLEAN_RAIL.match(n))


def parse_ohms(text: str) -> float | None:
    """A resistance as typed: 10k, 4.7 kΩ, 2 ohm, 1M2, OL / open / inf
    (a meter's open circuit: infinite). None if it isn't one."""
    t = str(text).strip().replace("Ω", "").replace(",", ".")
    t = re.sub(r"\s*ohms?$", "", t, flags=re.I).strip()
    if re.fullmatch(r"(?i)o\.?l\.?|open|inf(inite)?|∞|>.*", t):
        return math.inf
    m = re.fullmatch(r"(\d+(?:\.\d+)?)\s*([rRkKmM]?)(\d*)", t)   # 4.7k, 4k7 (RKM), 1M2
    if not m or (m.group(3) and "." in m.group(1)):
        return None
    mult = {"": 1, "r": 1, "R": 1, "k": 1e3, "K": 1e3, "m": 1e6, "M": 1e6}[m.group(2)]
    return float(m.group(1) + ("." + m.group(3) if m.group(3) else "")) * mult


def parse_volts(text: str) -> float | None:
    """A voltage as typed: 3.29, 3.29 V, 3290 mV, -5.1V."""
    t = str(text).strip().replace(",", ".")
    m = re.fullmatch(r"([+-]?\d+(?:\.\d+)?)\s*(m?)\s*V?", t, re.I)
    if not m:
        return None
    v = float(m.group(1))
    return v / 1000 if m.group(2) else v


def fmt_ohms(v: float) -> str:
    if math.isinf(v):
        return "open"
    for unit, k in (("MΩ", 1e6), ("kΩ", 1e3)):
        if v >= k:
            return f"{v / k:g} {unit}"
    return f"{v:g} Ω"


# ------------------------------------------------------------------ the plan
def _pads(data: dict) -> list[dict]:
    """The PCB's pads with their net's name and side (top/bottom/both)."""
    nets = [n.get("name", "") for n in data.get("nets", [])]
    layers = [l.get("name", "") for l in data.get("layers", [])]
    out = []
    for it in data.get("items", []):
        if it.get("k") != "p" or it.get("s") == 2:  # 2: removed (an old..new pair; here REV..REV)
            continue
        names = {layers[i] for i in it.get("l", []) if 0 <= i < len(layers)}
        side = "both" if it.get("dr", 0) > 0 else "bottom" if "B.Cu" in names and "F.Cu" not in names else "top"
        n = it.get("n", 0)
        out.append({"ref": it.get("ref", ""), "pin": str(it.get("pin", "")), "x": it.get("x", 0.0), "y": it.get("y", 0.0),
                    "w": it.get("sw", 0.0), "h": it.get("sh", 0.0), "drill": it.get("dr", 0.0), "side": side,
                    "net": nets[n] if 0 <= n < len(nets) else ""})
    return out


def _pitch(pads: list[dict]) -> float:
    """The smallest distance between two of a part's pad centres (inf for < 2)."""
    best = math.inf
    for i, a in enumerate(pads):
        for b in pads[i + 1:]:
            d = math.hypot(a["x"] - b["x"], a["y"] - b["y"])
            if 0 < d < best:
                best = d
    return best


def _lib_name(lib_id: str) -> str:
    return lib_id.split(":", 1)[-1]


def _probe_score(p: dict, sym: dict, fine: set[str]) -> float:
    """How easy a pad is to put a probe on: test points, then through-hole,
    big, top-side and connector pads; never a fine-pitch part's pins."""
    ref = p["ref"]
    s = 0.0
    lib = sym.get("lib_id", "") + " " + sym.get("footprint", "")
    if re.match(r"^TP\d", ref) or "TestPoint" in lib:
        s += 100
    if p["drill"] > 0:
        s += 30
    if p["side"] != "bottom":
        s += 10
    s += min(min(p["w"], p["h"]), 2.0) * 10
    if re.match(r"^(J|P|CN|X)\d", ref):
        s += 10
    if ref in fine:
        s -= 60
    return s


def _probe(p: dict, why: str) -> dict:
    return {"ref": p["ref"], "pin": p["pin"], "x": p["x"], "y": p["y"], "side": p["side"], "net": p["net"], "why": why}


def _why(p: dict, sym: dict) -> str:
    lib = sym.get("lib_id", "") + " " + sym.get("footprint", "")
    if re.match(r"^TP\d", p["ref"]) or "TestPoint" in lib:
        return "test point"
    if p["drill"] > 0:
        return "through-hole pad"
    return "pad" + (" (bottom)" if p["side"] == "bottom" else "")


def plan(data: dict) -> dict:
    """The generic checks for a board: {sections: [{id, title, hint, checks:
    [...]}], ground}. Each check: {id, kind (look | short | volt), title,
    what, ref?, pad?, probes?, net?, expect?}."""
    sch = (data.get("schematic") or {}).get("new") or {}
    syms = {s.get("ref", ""): s for s in sch.get("symbols", [])}
    pin_names: dict[str, dict[str, str]] = {}   # ref -> pin number -> name
    for n in sch.get("nets", []):
        for node in n.get("nodes", []):
            pin_names.setdefault(node.get("ref", ""), {})[str(node.get("pin", ""))] = str(node.get("name", ""))
    pads = _pads(data)
    by_ref: dict[str, list[dict]] = {}
    for p in pads:
        if p["ref"]:
            by_ref.setdefault(p["ref"], []).append(p)
    fine = {r for r, ps in by_ref.items() if len(ps) >= 3 and _pitch(ps) <= FINE_PITCH}

    # Look: polarised and fine-pitch parts.
    look = []
    for ref in sorted(by_ref, key=_ref_key):
        sym, ps = syms.get(ref, {}), by_ref[ref]
        lib, fp = _lib_name(sym.get("lib_id", "")), sym.get("footprint", "")
        names = pin_names.get(ref, {})
        pad, what = None, []
        cathode = next((num for num, nm in names.items() if nm.upper() in _DIODE_PIN), None)
        if cathode is not None and (re.match(r"^(D|LED|CR|ZD)\d", ref) or re.search(r"(^|_)(D|LED)", lib)):
            pad, what = cathode, ["cathode (the band) at the ringed pad"]
        elif re.match(r"^(CP|C_Polarized|C_Pol)", lib) or re.search(r"CP_(Elec|Radial|Axial|Tantalum)|Tantalum", fp):
            pad, what = "1", ["+ at the ringed pad (the stripe is −)"]
        elif re.match(r"^(U|IC)\d", ref) and len(ps) >= 3:
            first = "1" if any(p["pin"] == "1" for p in ps) else "A1" if any(p["pin"] == "A1" for p in ps) else None
            if first:
                pad, what = first, [f"pin {first} (the dot or notch) at the ringed pad"]
        if ref in fine:
            what.append(f"no bridges ({_pitch(ps):.2g} mm pitch)")
        if not what:
            continue
        if pad is not None and not any(p["pin"] == pad for p in ps):
            pad = None
        look.append({"id": f"look:{ref}", "kind": "look", "ref": ref, "pad": pad,
                     "title": ref + (f" · {sym['value']}" if sym.get("value") else ""),
                     "what": (lambda w: w[0].upper() + w[1:])(" · ".join(what))})

    # Rails: nets by name, with pads on the board.
    by_net: dict[str, list[dict]] = {}
    for p in pads:
        if p["net"]:
            by_net.setdefault(p["net"], []).append(p)
    grounds = sorted((n for n in by_net if is_ground(n)), key=lambda n: -len(by_net[n]))
    ground = grounds[0] if grounds else ""
    # Nets with a power pin on them (the schematic's pin types).
    powered = {short_name(n.get("name", "")) for n in sch.get("nets", [])
               if any(x.get("type") in ("power_in", "power_out") for x in n.get("nodes", []))}
    rails = sorted((n for n in by_net if is_rail(n, short_name(n) in powered) and len(by_net[n]) >= 2),
                   key=lambda n: (expected_volts(n) is None, -(expected_volts(n) or 0), short_name(n)))

    def best(net: str, near: dict | None = None) -> dict | None:
        cands = by_net.get(net, [])
        if not cands:
            return None
        def score(p: dict) -> float:
            s = _probe_score(p, syms.get(p["ref"], {}), fine)
            if near is not None:
                s -= math.hypot(p["x"] - near["x"], p["y"] - near["y"]) * 0.5
                s += 5 if p["side"] == near["side"] or "both" in (p["side"], near["side"]) else -20
            return s
        p = max(cands, key=score)
        return _probe(p, _why(p, syms.get(p["ref"], {})))

    shorts, volts = [], []
    for net in rails:
        plus = best(net)
        minus = best(ground, plus) if ground and plus else None
        probes = [x for x in (plus, minus) if x]
        name, v = short_name(net), expected_volts(net)
        if ground:
            shorts.append({"id": f"short:{name}", "kind": "short", "net": net, "ground": ground, "probes": probes,
                           "title": f"{name} to {short_name(ground)}", "what": "",
                           "expect": {"min_ohms": SHORT_OHMS}})
        check = {"id": f"volt:{name}", "kind": "volt", "net": net, "ground": ground, "probes": probes, "title": name}
        if v is not None:
            lo, hi = sorted((v * (1 - TOLERANCE), v * (1 + TOLERANCE)))
            check["expect"] = {"volts": v, "min": round(lo, 3), "max": round(hi, 3)}
            check["what"] = f"{lo:.2f} to {hi:.2f} V"
        else:
            check["what"] = "its name says no voltage: note what it reads"
        volts.append(check)

    sections = [
        {"id": "look", "title": "Look over the board", "icon": "visibility",
         "hint": "Before power: parts easy to get wrong. Click one to find it on the board.",
         "checks": look},
        {"id": "short", "title": "Shorts, power off", "icon": "power_off",
         "hint": f"Unpowered, meter on Ω, each rail to {short_name(ground)}: under {SHORT_OHMS:g} Ω is a short. "
                 "Click one to see where to probe.", "checks": shorts},
        {"id": "volt", "title": "Rails, powered", "icon": "bolt",
         "hint": f"Powered (current-limited if you can), each rail to {short_name(ground) or 'ground'}, "
                 f"within {TOLERANCE * 100:g}% of its name.",
         "checks": volts},
    ]
    return {"sections": [s for s in sections if s["checks"]], "ground": ground}


def _ref_key(ref: str) -> tuple:
    m = re.match(r"^([A-Za-z_#]*)(\d*)(.*)$", ref)
    return (m.group(1), int(m.group(2)) if m.group(2) else 0, m.group(3)) if m else (ref, 0, "")


@lru_cache(maxsize=8)
def _plan_of(path: str, mtime: float) -> dict:
    import json

    return plan(json.loads(Path(path).read_text(encoding="utf-8")))


def plan_file(path: str | Path) -> dict:
    """plan() of a board data file, kept while the file is the same."""
    p = Path(path)
    return _plan_of(str(p), p.stat().st_mtime)


def find(pl: dict, check_id: str) -> dict | None:
    return next((c for s in pl["sections"] for c in s["checks"] if c["id"] == check_id), None)


# ----------------------------------------------------------------- results
def judge(check: dict, status: str | None, value: str) -> tuple[str, str]:
    """A result: (status, note). A value decides the status when the check
    has an expectation (a short, a rail's voltage); else the status given
    (ok | problem | "" to clear) stands."""
    value, status = str(value or "").strip(), status or ""
    exp = check.get("expect") or {}
    if value and check["kind"] == "short":
        ohms = parse_ohms(value)
        if ohms is None:
            raise ValueError(f"{value!r} isn't a resistance (10k, 4.7 kΩ, OL)")
        if ohms < exp.get("min_ohms", SHORT_OHMS):
            return "problem", f"{fmt_ohms(ohms)}: a short?"
        return "ok", fmt_ohms(ohms)
    if value and check["kind"] == "volt":
        v = parse_volts(value)
        if v is None:
            raise ValueError(f"{value!r} isn't a voltage (3.3, 3.29 V, 3290 mV)")
        if "min" in exp and not exp["min"] <= v <= exp["max"]:
            return "problem", f"{v:g} V, expected {exp['min']:g} to {exp['max']:g} V"
        return (status if status in ("ok", "problem") else "ok"), f"{v:g} V"
    if status not in ("ok", "problem", ""):
        raise ValueError("a check is ok, a problem, or not done")
    return status or "", ""
