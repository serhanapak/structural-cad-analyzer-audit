import json
import subprocess
import sys
from pathlib import Path
import ezdxf

from temizle import temizle
from aks import aks_uret
from pafta.rapor import AnalizRaporu


def test_temizle_ve_aks_uret_python_api_rapor_dondurur(tmp_path):
    doc = ezdxf.new()
    doc.header["$INSUNITS"] = 5
    doc.layers.add("KOLON")
    doc.layers.add("KIRIS")
    msp = doc.modelspace()

    for cx in (0, 400):
        msp.add_lwpolyline(
            [(cx - 15, -15), (cx + 15, -15), (cx + 15, 15), (cx - 15, 15)],
            close=True,
            dxfattribs={"layer": "KOLON"},
        )
    msp.add_line((0, -12.5), (400, -12.5), dxfattribs={"layer": "KIRIS"})
    msp.add_line((0, 12.5), (400, 12.5), dxfattribs={"layer": "KIRIS"})

    giris = tmp_path / "plan.dxf"
    cikis_t = tmp_path / "temiz.dxf"
    cikis_a = tmp_path / "aks.dxf"
    doc.saveas(giris)

    # API çağrısı: temizle
    rapor_t = temizle(str(giris), str(cikis_t), birim="cm")
    assert isinstance(rapor_t, AnalizRaporu)
    assert rapor_t.kolon_sayisi == 2
    assert rapor_t.kiris_sayisi == 1

    # JSON dönüşümü doğrulaması
    json_metni = rapor_t.to_json()
    veri = json.loads(json_metni)
    assert veri["kolon_sayisi"] == 2
    assert veri["birim"] == "cm"
    assert "bulgu_ozeti" in veri
    assert veri["poly_kolon_sayisi"] == 2
    assert veri["blok_kolon_sayisi"] == 0
    assert veri["perde_eksen_sayisi"] == 0
    assert veri["birim_baslik"] == rapor_t.birim_baslik
    assert veri["cikis_dosyasi"] == str(cikis_t)

    # API çağrısı: aks_uret
    rapor_a = aks_uret(str(cikis_t), str(cikis_a), birim="cm")
    assert isinstance(rapor_a, AnalizRaporu)
    assert rapor_a.dusey_aks_sayisi == 2
    assert rapor_a.yatay_aks_sayisi == 1
    aks_json = json.loads(rapor_a.to_json())
    assert aks_json["dusey_aks_sayisi"] == 2
    assert aks_json["yatay_aks_sayisi"] == 1
    assert aks_json["aciklik_x"] == rapor_a.aciklik_x


def test_cli_json_argumani_gecerli_json_uretir(tmp_path):
    doc = ezdxf.new()
    doc.layers.add("KOLON")
    doc.modelspace().add_lwpolyline(
        [(0, 0), (30, 0), (30, 60), (0, 60)],
        close=True,
        dxfattribs={"layer": "KOLON"},
    )
    giris = tmp_path / "tek_kolon.dxf"
    cikis = tmp_path / "out.dxf"
    doc.saveas(giris)

    kok = Path(__file__).resolve().parent.parent
    r = subprocess.run(
        [sys.executable, str(kok / "temizle.py"), str(giris), str(cikis), "--json", "--birim", "cm"],
        capture_output=True,
        text=True,
    )
    assert r.returncode == 0
    veri = json.loads(r.stdout)
    assert veri["kolon_sayisi"] == 1
    assert "bulgular" in veri


def test_standart_cli_perde_dislamalarini_ve_birim_celiskisini_gosterir(tmp_path, capsys):
    from ezdxf.xclip import XClip

    doc = ezdxf.new("AC1015")
    doc.header["$INSUNITS"] = 4
    for layer in ("KOLON", "KIRIS", "AKS", "PERDE"):
        doc.layers.add(layer)

    # Düzlem doğrultusu desteklenmeyen Hatch, perde adayı olarak sayılmamalı
    # ve standart metin raporunda dışlama nedeni görünmelidir.
    hatch = doc.modelspace().add_hatch(
        dxfattribs={"layer": "PERDE", "extrusion": (0, 0.6, 0.8)}
    )
    hatch.paths.add_polyline_path(
        [(0, 0), (30, 0), (30, 180), (0, 180)], is_closed=True
    )

    leaf = doc.blocks.new("CLI_WALL_LEAF")
    leaf.add_lwpolyline(
        [(0, 0), (30, 0), (30, 180), (0, 180)],
        close=True,
        dxfattribs={"layer": "PERDE"},
    )
    nested = doc.blocks.new("CLI_WALL_NESTED")
    nested.add_blockref("CLI_WALL_LEAF", (0, 0), dxfattribs={"layer": "PERDE"})
    doc.modelspace().add_blockref("CLI_WALL_NESTED", (500, 0), dxfattribs={"layer": "0"})

    clipped = doc.modelspace().add_blockref(
        "CLI_WALL_LEAF", (1000, 0), dxfattribs={"layer": "PERDE"}
    )
    XClip(clipped).set_block_clipping_path(
        [(0, 0), (100, 0), (100, 100), (0, 100)]
    )

    source = tmp_path / "perde_dislamalari.dxf"
    output = tmp_path / "perde_dislamalari_out.dxf"
    doc.saveas(source)

    rapor = temizle(
        str(source),
        str(output),
        katman_secimleri={
            "KOLON": ["KOLON"],
            "KIRIS": ["KIRIS"],
            "AKS": ["AKS"],
            "PERDE": ["PERDE"],
        },
        birim="cm",
    )
    console = capsys.readouterr().out
    json_bulgulari = rapor.to_dict()["bulgular"]

    expected = {
        "PERDE_HATCH_GECERSIZ",
        "PERDE_IC_ICE_INSERT_DESTEKLENMIYOR",
        "PERDE_INSERT_XCLIP_DESTEKLENMIYOR",
        "BIRIM_SECIM_BASLIK_CELISKISI",
    }
    assert expected <= {b["kod"] for b in json_bulgulari}
    assert all(code in console for code in expected)
    assert all(
        b["mesaj"] in console
        for b in json_bulgulari
        if b["siddet"] in ("UYARI", "HATA")
    )
    assert console.count("BIRIM_SECIM_BASLIK_CELISKISI") == 1
    assert "birim doğrulanmadı" in console


def test_konsol_bulgulari_tekrarlari_kod_ve_adetle_ozetler():
    from pafta.hata import Bulgu

    report = AnalizRaporu(bulgular=[
        Bulgu("PERDE_HATCH_GECERSIZ", "UYARI", "HATCH doğrulanamadı", handle="A1"),
        Bulgu("PERDE_HATCH_GECERSIZ", "UYARI", "HATCH doğrulanamadı", handle="A2"),
    ])

    console = report.konsol_raporu()

    assert console.count("PERDE_HATCH_GECERSIZ") == 1
    assert "(2)" in console
    assert "HATCH doğrulanamadı" in console
