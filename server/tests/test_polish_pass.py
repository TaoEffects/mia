"""Targeted tests for the Chat & Mia.gent polish pass."""
import asyncio
import time
import xml.etree.ElementTree as ET
import zipfile
from io import BytesIO
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from mia.agent import export_zip_name, system_telemetry
from mia.agent_runner import build_plan_reminder, build_resume_prompt, classify_memory_pressure, memory_pressure
from mia.chat import limited_response
from mia.security import Admission
from mia.tools.tableur import _cell_display_width, build_xlsx


def test_export_zip_name_slug_and_version():
    assert export_zip_name("Mon Super Site !", 3) == "mon-super-site-v3.zip"
    assert export_zip_name("Café & Crème", 1) == "cafe-creme-v1.zip"
    assert export_zip_name("   ", 0) == "mia-gent-v1.zip"
    assert export_zip_name("!!!", 5) == "mia-gent-v5.zip"


def test_system_telemetry_shape():
    info = system_telemetry()
    assert isinstance(info, dict)
    for k in ("ram_available_gb", "ram_total_gb", "apu_temp_c"):
        val = info.get(k)
        assert val is None or isinstance(val, (int, float))


def test_tableur_cell_display_width_and_xlsx_autosize():
    assert _cell_display_width("hello") > 4.5
    # CJK characters are wider than ASCII
    assert _cell_display_width("日本語") > _cell_display_width("abc")
    # Multi-line takes longest line
    assert _cell_display_width("a\nlongue ligne\nb") == _cell_display_width("longue ligne")

    md = (
        "## Dépenses\n"
        "| Catégorie | Description détaillée | Montant |\n"
        "| --- | --- | --- |\n"
        "| Courses | Légumes frais et pain de campagne très complet pour la semaine | 1250.50 € |\n"
        "| 日本語メモ | テスト | 42 € |\n"
    )
    data, _text = build_xlsx("Budget Maison", md)
    with zipfile.ZipFile(BytesIO(data)) as zf:
        sheet_xml = zf.read("xl/worksheets/sheet1.xml")
    root = ET.fromstring(sheet_xml)
    ns = {"s": "http://schemas.openxmlformats.org/spreadsheetml/2006/main"}
    cols = {int(c.attrib["min"]): float(c.attrib["width"]) for c in root.findall(".//s:col", ns)}
    rows = {int(r.attrib["r"]): float(r.attrib["ht"]) for r in root.findall(".//s:row", ns) if "ht" in r.attrib}
    # Column 1 width accommodates "Catégorie" + header padding and CJK
    assert cols[1] >= 14
    # Column 2 width accommodates long description up to wrap cap
    assert cols[2] >= 24
    # Column 3 width accommodates formatted euro "1 250,50 €"
    assert cols[3] >= 12
    # Long wrapped row 2 has taller row height than single-line row 3
    assert rows[2] >= rows[3]


def test_admission_reaps_stale_leases():
    adm = Admission()
    adm.take("u1")
    adm.take("u1")
    with pytest.raises(HTTPException) as exc:
        adm.take("u1")
    assert exc.value.status_code == 429
    # Simulate stale leases older than TTL
    adm._leases["u1"] = [time.monotonic() - 10_000, time.monotonic() - 10_000]
    adm.take("u1")
    assert adm.counts.get("u1") == 1
    adm.release("u1")
    assert not adm.counts


def test_limited_response_releases_even_if_never_consumed():
    async def run():
        adm = Admission()
        adm.take("u1")
        state = SimpleNamespace(
            admission=adm,
            tasks=set(),
            answer_views={},
        )

        async def source():
            yield 'data: {"type":"delta","text":"hi"}\n\n'

        # Call limited_response WITHOUT iterating over the returned generator
        _gen = limited_response(state, source(), "u1")
        # Wait briefly for eager producer task to complete and release admission
        for _ in range(50):
            if not adm.counts:
                break
            await asyncio.sleep(0.01)
        assert not adm.counts

    asyncio.run(run())


def test_build_plan_reminder_and_never_auto_done():
    assert build_plan_reminder([], reason="test") is None
    assert build_plan_reminder([{"id": "1", "title": "Init", "status": "done"}], reason="test") is None
    plan = [
        {"id": "1", "title": "Installer Three.js", "status": "in_progress"},
        {"id": "2", "title": "Scène 3D", "status": "pending"},
    ]
    msg = build_plan_reminder(plan, reason="rappel périodique")
    assert msg is not None
    assert "0/2" in msg
    assert "update_plan" in msg
    assert "vérifiées" in msg
    # Plan must remain untouched (no automatic marking as done)
    assert plan[0]["status"] == "in_progress"
    assert plan[1]["status"] == "pending"


def test_build_resume_prompt_does_not_nest():
    p1 = build_resume_prompt({"notes": ""}, ["index.html"], {"prompt": "Crée un jeu 3D", "error": "boucle"})
    p2 = build_resume_prompt({"notes": ""}, ["index.html"], {"prompt": p1, "error": "boucle 2"})
    assert p2.count("Demande initiale interrompue :") == 1
    assert "Crée un jeu 3D" in p2


def test_memory_pressure_classification_and_shape():
    # Real PS5 Qwen4 scenario: low MemAvailable (25-130 MiB), plenty of swap (10 GiB), near-zero PSI -> normal!
    assert classify_memory_pressure(25.0, 10000.0, 0.01) == "normal"
    assert classify_memory_pressure(100.0, 10000.0, 2.0) == "normal"
    # Moderate PSI or low swap + low RAM
    assert classify_memory_pressure(100.0, 10000.0, 12.5) == "moderate"
    assert classify_memory_pressure(90.0, 700.0, 1.0) == "moderate"
    # Critical: high PSI thrashing OR both RAM and swap exhausted
    assert classify_memory_pressure(300.0, 5000.0, 28.0) == "critical"
    assert classify_memory_pressure(30.0, 300.0, 1.0) == "critical"

    level, metrics = memory_pressure()
    assert level in {"normal", "moderate", "critical"}
    assert isinstance(metrics, dict)
    assert "available_mib" in metrics and "swap_free_mib" in metrics and "psi_full_avg10" in metrics


def test_resume_prompt_with_guidance():
    p = build_resume_prompt(
        {"notes": ""}, ["index.html"],
        {"prompt": "Crée un jeu 3D", "error": "boucle"},
        guidance="Utilise un clic bouton au lieu de pointerlock",
    )
    assert "Utilise un clic bouton au lieu de pointerlock" in p


def test_manual_checkpoints_preserved_separately(tmp_path):
    from mia.agent_store import AgentStore
    store = AgentStore(tmp_path)
    proj = store.create("u1", "Test CP")
    pid = proj["id"]
    store.write(pid, "index.html", "<h1>v0</h1>")
    m1 = store.create_checkpoint(pid, "Sauvegarde manuelle", auto=False)
    for i in range(13):
        store.write(pid, "index.html", f"<h1>v{i+1}</h1>")
        store.create_checkpoint(pid, f"auto {i}", auto=True)
    cps = store.checkpoints(pid)
    manuals = [c for c in cps if not c["auto"]]
    autos = [c for c in cps if c["auto"]]
    assert len(manuals) == 1 and manuals[0]["id"] == m1["id"]
    assert len(autos) == 10
