"""Checks after assembly (checks.py): the generic plan from the design, the
values typed in, and results kept per board."""

import asyncio
import json
import math
from pathlib import Path

import pytest

from kigit_gui import bom, builds, checks, notices


def _pad(ref, pin, net, x, y, w=1.0, h=1.0, drill=0.0, layers=(0,)):
    return {"k": "p", "s": 0, "ref": ref, "pin": pin, "n": net, "x": x, "y": y, "sw": w, "sh": h, "dr": drill,
            "l": list(layers), "a": 0, "shape": "rect"}


NETS = ["", "GND", "+3V3", "VBUS", "Net-(D1-K)", "/power/VSYS", "SDA",
        "SPI_CLK_3V3", "5V_EN", "3V3_SYS", "3V3_VIN"]   # 7-10: only 3V3_SYS and 3V3_VIN have power pins
BOARD = {
    "layers": [{"name": "F.Cu"}, {"name": "B.Cu"}],
    "nets": [{"name": n} for n in NETS],
    "items": [
        # U1: 0.5 mm pitch, pin 1 on +3V3, pin 2 GND
        _pad("U1", "1", 2, 10.0, 10.0, 0.3, 1.2), _pad("U1", "2", 1, 10.5, 10.0, 0.3, 1.2),
        _pad("U1", "3", 6, 11.0, 10.0, 0.3, 1.2), _pad("U1", "4", 5, 11.5, 10.0, 0.3, 1.2),
        # D1: cathode is pad 2 here (not pad 1)
        _pad("D1", "1", 3, 20.0, 10.0), _pad("D1", "2", 4, 22.0, 10.0),
        _pad("C1", "1", 2, 30.0, 10.0), _pad("C1", "2", 1, 32.0, 10.0),   # polarised cap
        _pad("R1", "1", 2, 40.0, 10.0, 0.6, 0.6), _pad("R1", "2", 6, 41.0, 10.0, 0.6, 0.6),
        _pad("TP1", "1", 2, 50.0, 30.0, 1.5, 1.5),                         # test point on +3V3
        _pad("J1", "1", 1, 52.0, 30.0, 1.7, 1.7, 1.0, (0, 1)),             # through-hole GND near TP1
        _pad("J1", "2", 3, 54.54, 30.0, 1.7, 1.7, 1.0, (0, 1)),            # VBUS
        _pad("J1", "3", 5, 57.08, 30.0, 1.7, 1.7, 1.0, (0, 1)),            # VSYS
        _pad("R2", "1", 5, 60.0, 10.0), _pad("R2", "2", 3, 61.0, 10.0),
        _pad("U2", "1", 7, 70.0, 10.0), _pad("U2", "2", 8, 72.0, 10.0),   # SPI_CLK_3V3, 5V_EN
        _pad("U2", "3", 9, 74.0, 10.0), _pad("U2", "4", 10, 76.0, 10.0),  # 3V3_SYS, 3V3_VIN
        _pad("R3", "1", 7, 70.0, 20.0), _pad("R3", "2", 8, 72.0, 20.0),
        _pad("R4", "1", 9, 74.0, 20.0), _pad("R4", "2", 10, 76.0, 20.0),
        {"k": "v", "n": 1, "x": 0, "y": 0, "w": 0.6, "dr": 0.3, "l": [0, 1], "s": 0},
    ],
    "schematic": {"new": {
        "symbols": [{"ref": "U1", "lib_id": "MCU:Thing", "value": "THING", "footprint": "Package_SO:TSSOP-4"},
                    {"ref": "D1", "lib_id": "Device:LED", "value": "RED", "footprint": "LED_SMD:LED_0603"},
                    {"ref": "C1", "lib_id": "Device:C_Polarized", "value": "100u", "footprint": "Capacitor_SMD:CP_Elec_5x5.4"},
                    {"ref": "R1", "lib_id": "Device:R", "value": "10k", "footprint": "Resistor_SMD:R_0603"},
                    {"ref": "TP1", "lib_id": "Connector:TestPoint", "value": "TP", "footprint": "TestPoint:TestPoint_Pad_D1.5mm"},
                    {"ref": "J1", "lib_id": "Connector:Conn_01x03", "value": "PWR", "footprint": "Connector_PinHeader_2.54mm:PinHeader_1x03"}],
        "nets": [{"name": "Net-(D1-K)", "nodes": [{"ref": "D1", "pin": "2", "name": "K", "type": "passive"}]},
                 {"name": "VBUS", "nodes": [{"ref": "D1", "pin": "1", "name": "A", "type": "passive"}]},
                 {"name": "SPI_CLK_3V3", "nodes": [{"ref": "U2", "pin": "1", "name": "CLK", "type": "input"}]},
                 {"name": "5V_EN", "nodes": [{"ref": "U2", "pin": "2", "name": "EN", "type": "input"}]},
                 {"name": "3V3_SYS", "nodes": [{"ref": "U2", "pin": "3", "name": "OUT", "type": "power_out"}]},
                 {"name": "3V3_VIN", "nodes": [{"ref": "U2", "pin": "4", "name": "VIN", "type": "power_in"}]}]}},
}


def _all(pl):
    return {c["id"]: c for s in pl["sections"] for c in s["checks"]}


def test_plan_from_the_design() -> None:
    pl = checks.plan(BOARD)
    assert pl["ground"] == "GND"
    assert [s["id"] for s in pl["sections"]] == ["look", "short", "volt"]
    c = _all(pl)
    # Look: the LED's cathode by its pin name (pad 2), the polarised cap's +, the IC's pin 1 and bridges.
    assert c["look:D1"]["pad"] == "2" and "cathode" in c["look:D1"]["what"].lower()
    assert c["look:C1"]["pad"] == "1" and "+" in c["look:C1"]["what"]
    assert c["look:U1"]["pad"] == "1" and "bridges (0.5 mm pitch)" in c["look:U1"]["what"]
    assert "look:R1" not in c and "look:J1" not in c and "look:TP1" not in c   # nothing to get wrong
    # Rails: by name, with a power pin or a name that's only a rail; the ones with a voltage first.
    # Not SDA, not a signal at 3.3 V (SPI_CLK_3V3), not a regulator's enable (5V_EN).
    assert [k for k in c if k.startswith("short:")] == ["short:VBUS", "short:+3V3", "short:3V3_SYS", "short:3V3_VIN", "short:VSYS"]
    assert "expect" not in c["volt:3V3_VIN"]   # the 3.3 V regulator's input isn't at 3.3 V
    # Where to probe: the test point for +3V3, and the through-hole GND pad next to it (not U1's pin).
    p = c["short:+3V3"]["probes"]
    assert (p[0]["ref"], p[0]["why"]) == ("TP1", "test point") and (p[1]["ref"], p[1]["pin"]) == ("J1", "1")
    assert c["volt:+3V3"]["expect"] == {"volts": 3.3, "min": 3.135, "max": 3.465}
    assert c["volt:VBUS"]["expect"]["volts"] == 5.0
    assert "expect" not in c["volt:VSYS"] and "no voltage" in c["volt:VSYS"]["what"]


def test_nothing_to_check() -> None:
    assert checks.plan({"nets": [], "items": [], "layers": []}) == {"sections": [], "ground": ""}


@pytest.mark.parametrize("name, volts", [
    ("+3V3", 3.3), ("+3.3V", 3.3), ("3.3V", 3.3), ("+1V8", 1.8), ("VCC_3V3", 3.3), ("-5V", -5.0),
    ("12V0", 12.0), ("VBUS", 5.0), ("/sheet/+12V", 12.0), ("+3.3VA", 3.3), ("VBAT", None), ("VDD", None),
    ("GND", None), ("SDA", None), ("3V3_VIN", None), ("5V_SW", None), ("3V3_SYS", 3.3)])
def test_voltage_from_the_name(name, volts) -> None:
    assert checks.expected_volts(name) == volts


def test_rails_and_grounds() -> None:
    assert all(checks.is_ground(n) for n in ["GND", "AGND", "GNDA", "VSS", "/x/GND", "PGND"])
    assert all(checks.is_rail(n) for n in ["+3V3", "VBAT", "VDD", "VCC_IO", "VBUS", "+5V"])
    assert not any(checks.is_rail(n) for n in ["GND", "SDA", "Net-(U1-VDD)", "unconnected-(U1-5V)", "VSYNC"])
    # Without a power pin, only a name that's nothing but a rail.
    assert all(checks.is_rail(n, powered=False) for n in ["+5V", "3V3", "5V0", "+3.3VA", "VBUS", "VCC", "VDDA"])
    assert not any(checks.is_rail(n, powered=False) for n in ["SPI_CLK_3V3", "UART_TX_1V8", "5V_EN", "VCC_IO", "PWR_GOOD"])


def test_values_as_typed() -> None:
    assert checks.parse_ohms("10k") == 10e3 and checks.parse_ohms("4k7") == 4.7e3
    assert checks.parse_ohms("4.7 kΩ") == 4.7e3 and checks.parse_ohms("2 ohm") == 2 and checks.parse_ohms("1M2") == 1.2e6
    assert math.isinf(checks.parse_ohms("OL")) and math.isinf(checks.parse_ohms("open"))
    assert checks.parse_ohms("abc") is None and checks.parse_ohms("4.7k7") is None
    assert checks.parse_volts("3.29") == 3.29 and checks.parse_volts("3290 mV") == 3.29 and checks.parse_volts("-5.1V") == -5.1
    assert checks.parse_volts("three") is None


def test_judging_results() -> None:
    c = _all(checks.plan(BOARD))
    assert checks.judge(c["short:+3V3"], None, "2") == ("problem", "2 Ω: a short?")
    assert checks.judge(c["short:+3V3"], None, "OL") == ("ok", "open")
    assert checks.judge(c["volt:+3V3"], None, "3.29") == ("ok", "3.29 V")
    assert checks.judge(c["volt:+3V3"], "ok", "2.9")[0] == "problem"          # the value decides
    assert checks.judge(c["volt:VSYS"], None, "4.1") == ("ok", "4.1 V")        # nothing to compare with
    assert checks.judge(c["look:D1"], "problem", "") == ("problem", "")
    assert checks.judge(c["look:D1"], "", "") == ("", "")                      # undone
    with pytest.raises(ValueError):
        checks.judge(c["short:+3V3"], None, "lots")
    with pytest.raises(ValueError):
        checks.judge(c["look:D1"], "maybe", "")


def test_results_kept_per_board_and_problems_reach_the_bell(monkeypatch, tmp_path: Path) -> None:
    from starlette.requests import Request

    from kigit_gui import app

    monkeypatch.setattr(app, "CACHE", tmp_path / "cache")
    (tmp_path / "cache").mkdir()
    (tmp_path / "cache" / "b.json").write_text(json.dumps(BOARD), encoding="utf-8")
    board = tmp_path / "proj" / "b.kicad_pcb"
    board.parent.mkdir()
    board.write_text("", encoding="utf-8")
    build = builds.new(board, "Run", 2).id
    builds.start_board(board, build, 1)
    job = bom.Job(str(board), "b", {"lines": [], "summary": {}}, board_json="b.json")
    bom.jobs["chk"] = job

    async def post(body: dict):
        data = json.dumps({"build": build, "action": "check", "n": 1, **body}).encode()

        async def receive():
            return {"type": "http.request", "body": data, "more_body": False}
        scope = {"type": "http", "method": "POST", "path": "/", "headers": [], "query_string": b""}
        return await bom._edit_boards("chk", Request(scope, receive))  # noqa: SLF001

    try:
        plan = json.loads(asyncio.run(bom._checks("chk")).body)  # noqa: SLF001
        assert plan["ready"] and plan["ground"] == "GND"
        notices.clear()
        assert asyncio.run(post({"id": "short:+3V3", "value": "2"})).status_code == 200
        saved = json.loads((board.parent / "kigit-builds" / build / "boards" / "1.json").read_text(encoding="utf-8"))
        assert saved["checks"]["short:+3V3"]["status"] == "problem" and saved["checks"]["short:+3V3"]["value"] == "2"
        assert [(n.level, n.title, n.go) for n in notices.items] == [("warning", "BOM: board #1: +3V3 to GND failed", "bom:check")]
        asyncio.run(post({"id": "short:+3V3", "value": "1"}))                 # still a problem: not told again
        assert len(notices.items) == 1
        asyncio.run(post({"id": "look:D1", "status": "ok"}))
        asyncio.run(post({"id": "short:+3V3", "value": ""}))                  # cleared
        b = builds.get_board(board, build, 1)
        assert set(b["checks"]) == {"look:D1"}
        assert asyncio.run(post({"id": "short:+3V3", "value": "lots"})).status_code == 400
        assert asyncio.run(post({"id": "look:nope", "status": "ok"})).status_code == 400
        assert builds.get_board(board, build, 1)["placed"] == []              # nothing else touched
    finally:
        bom.jobs.pop("chk", None)
