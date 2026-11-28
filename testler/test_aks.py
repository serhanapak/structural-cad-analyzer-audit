import subprocess
import sys
from pathlib import Path

import ezdxf
import pytest
from pafta.aks import kaynak_akslari_oku
from pafta.birim import Ayar
from pafta.aks import akslari_isle
from pafta.kolon import KolonBilgi


KOK = Path(__file__).resolve().parent.parent


def test_aks_ayni_dosyada_tekrar_calistirilinca_mukerrer_uretmez(tmp_path):
    dosya = tmp_path / "kat.dxf"
    doc = ezdxf.new()
    msp = doc.modelspace()
    for x in (0, 500):
        for y in (0, 500):
            msp.add_lwpolyline(
                [(x, y), (x + 30, y), (x + 30, y + 30), (x, y + 30)],
                close=True,
                dxfattribs={"layer": "KOLON"},
            )
    elle_cizilen = msp.add_circle((200, 200), 10, dxfattribs={"layer": "AKS"})
    elle_handle = elle_cizilen.dxf.handle
    doc.saveas(dosya)

    komut = [sys.executable, str(KOK / "aks.py"), str(dosya), str(dosya), "--birim", "cm"]
    subprocess.run(komut, check=True, capture_output=True, text=True)
    ilk_doc = ezdxf.readfile(dosya)
    ilk_msp = ilk_doc.modelspace()
    ilk_adet = len(ilk_msp.query('*[layer=="AKS"]'))
    ilk_isaretli = sum(e.has_xdata("PAFTA_ARACI") for e in ilk_msp)

    subprocess.run(komut, check=True, capture_output=True, text=True)
    ikinci_doc = ezdxf.readfile(dosya)
    ikinci_msp = ikinci_doc.modelspace()
    ikinci_adet = len(ikinci_msp.query('*[layer=="AKS"]'))
    ikinci_isaretli = sum(e.has_xdata("PAFTA_ARACI") for e in ikinci_msp)

    assert ikinci_adet == ilk_adet
    assert ilk_isaretli == ikinci_isaretli == 12
    assert elle_handle in {e.dxf.handle for e in ikinci_msp}


def test_egik_kaynak_aks_geometrisi_sessizce_yok_sayilmaz():
    doc = ezdxf.new()
    msp = doc.modelspace()
    msp.add_line((0, 0), (100, 100), dxfattribs={"layer": "AXIS"})
    msp.add_line((1, 1), (1, 1), dxfattribs={"layer": "AXIS"})

    result = kaynak_akslari_oku(doc, msp, ["AXIS"], Ayar.olustur("mm"))

    assert result is not None
    assert result.kaynak_akslar == []
    assert len(result.kaynak_aks_adaylari) == 1
    assert result.kaynak_aks_adaylari[0]["durum"] == "EGLI_LINE_DESTEKLENMIYOR"
    assert result.kaynak_aks_adaylari[0]["kaynak_handle"] == next(iter(msp.query("LINE"))).dxf.handle
    assert any(b.kod == "AKS_EGIK_GEOMETRI_DESTEKLENMIYOR" for b in result.bulgular)
    assert any(b.kod == "AKS_LINE_DEJENER" for b in result.bulgular)


def test_yakin_paralel_kaynak_akslar_birbirine_birlestirilmez():
    doc = ezdxf.new()
    msp = doc.modelspace()
    msp.add_line((10, 0), (10, 100), dxfattribs={"layer": "AXIS"})
    msp.add_line((10.004, 0), (10.004, 100), dxfattribs={"layer": "AXIS"})

    result = kaynak_akslari_oku(doc, msp, ["AXIS"], Ayar.olustur("mm"))

    assert result is not None
    assert result.dusey_aks_sayisi == 2
    assert [a["kaynak_handlelar"] for a in result.kaynak_akslar] == [
        [e.dxf.handle] for e in msp.query("LINE")
    ]


def test_text_ankraji_iki_aks_balonu_icin_ayni_anda_aday_ise_belirsizdir():
    doc = ezdxf.new()
    msp = doc.modelspace()
    for x in (0, 1):
        msp.add_line((x, 0), (x, 100), dxfattribs={"layer": "AXIS"})
        msp.add_circle((x, 0), 2, dxfattribs={"layer": "AXIS"})
        msp.add_circle((x, 100), 2, dxfattribs={"layer": "AXIS"})
    msp.add_text("A", dxfattribs={"layer": "AXIS", "height": 1}).dxf.insert = (0.5, 0)
    msp.add_text("A", dxfattribs={"layer": "AXIS", "height": 1}).dxf.insert = (0.5, 100)

    result = kaynak_akslari_oku(doc, msp, ["AXIS"], Ayar.olustur("mm"))

    assert result is not None
    assert len(result.kaynak_akslar) == 2
    assert all(a["etiket"] is None for a in result.kaynak_akslar)
    assert any(b.kod == "AKS_ETIKET_ESLESMESI_BELIRSIZ" for b in result.bulgular)


def test_xclipli_insert_aks_geometrisi_uyariyla_disarida_birakilir():
    from ezdxf.xclip import XClip

    doc = ezdxf.new()
    doc.layers.add("AXIS")
    block = doc.blocks.new("AXIS_BLOCK")
    block.add_line((0, 0), (0, 100), dxfattribs={"layer": "AXIS"})
    insert = doc.modelspace().add_blockref("AXIS_BLOCK", (0, 0), dxfattribs={"layer": "AXIS"})
    XClip(insert).set_block_clipping_path([(-10, -10), (10, -10), (10, 10), (-10, 10)])

    result = kaynak_akslari_oku(doc, doc.modelspace(), ["AXIS"], Ayar.olustur("mm"))

    assert result is not None
    assert result.kaynak_akslar == []
    assert any(b.kod == "AKS_XCLIP_DESTEKLENMIYOR" for b in result.bulgular)


def test_analiz_bolgesi_disindaki_desteklenmeyen_hatch_aks_adayi_yapilmaz():
    doc = ezdxf.new()
    hatch = doc.modelspace().add_hatch(dxfattribs={"layer": "AXIS"})
    hatch.paths.add_polyline_path([(100, 100), (120, 100), (120, 120), (100, 120)], is_closed=True)

    result = kaynak_akslari_oku(doc, doc.modelspace(), ["AXIS"], Ayar.olustur("mm"), (0, 0, 20, 20))

    assert result is None


def test_donmus_olcekli_insertte_katman_sifir_ve_kaynak_zinciri_korunur():
    doc = ezdxf.new()
    doc.layers.add("AXIS")
    block = doc.blocks.new("AXIS_BLOCK")
    child = block.add_line((0, 0), (0, 100), dxfattribs={"layer": "0"})
    insert = doc.modelspace().add_blockref(
        "AXIS_BLOCK", (100, 100), dxfattribs={"layer": "AXIS", "rotation": 90, "xscale": -2, "yscale": 2}
    )

    result = kaynak_akslari_oku(doc, doc.modelspace(), ["AXIS"], Ayar.olustur("mm"))

    assert result is not None
    assert result.dusey_aks_sayisi == 0 and result.yatay_aks_sayisi == 1
    axis = result.kaynak_akslar[0]
    assert axis["katman"] == "AXIS"
    assert axis["kaynak_handlelar"] == [child.dxf.handle]
    assert axis["kaynak_insert_handle"] == insert.dxf.handle
    assert axis["insert_zinciri"] == [insert.dxf.handle]
    assert axis["yerlesim_kimligi"] == f"{insert.dxf.handle}:0"
    assert axis["koordinat"] == pytest.approx(100)
    assert axis["bitis"] - axis["baslangic"] == pytest.approx(200)


def test_minsert_aks_yerlesimleri_ayri_kaynak_kimligi_tasir():
    doc = ezdxf.new()
    doc.layers.add("AXIS")
    block = doc.blocks.new("AXIS_ARRAY")
    child = block.add_line((0, 0), (0, 100), dxfattribs={"layer": "0"})
    insert = doc.modelspace().add_blockref(
        "AXIS_ARRAY", (100, 0), dxfattribs={"layer": "AXIS", "column_count": 2, "column_spacing": 200}
    )

    result = kaynak_akslari_oku(doc, doc.modelspace(), ["AXIS"], Ayar.olustur("mm"))

    assert result is not None
    assert result.dusey_aks_sayisi == 2
    assert all(axis["kaynak_handlelar"] == [child.dxf.handle] for axis in result.kaynak_akslar)
    assert all(axis["kaynak_insert_handle"] == insert.dxf.handle for axis in result.kaynak_akslar)
    assert len({axis["yerlesim_kimligi"] for axis in result.kaynak_akslar}) == 2


def test_nested_insert_kapsam_disi_geometriyi_uyariyla_bildirir():
    doc = ezdxf.new()
    doc.layers.add("AXIS")
    inner = doc.blocks.new("INNER")
    inner.add_line((0, 0), (0, 100), dxfattribs={"layer": "AXIS"})
    outer = doc.blocks.new("OUTER")
    nested = outer.add_blockref("INNER", (0, 0), dxfattribs={"layer": "OTHER"})
    doc.modelspace().add_blockref("OUTER", (0, 0), dxfattribs={"layer": "AXIS"})

    result = kaynak_akslari_oku(doc, doc.modelspace(), ["AXIS"], Ayar.olustur("mm"))

    assert result is not None
    assert result.kaynak_akslar == []
    finding = next(b for b in result.bulgular if b.kod == "AKS_NESTED_INSERT_DESTEKLENMIYOR")
    assert finding.handle == nested.dxf.handle
    assert finding.detay["insert_zinciri"][-1] == nested.dxf.handle


def test_farkli_yonlerde_tekrarlanan_etiketler_kaynak_aks_olarak_kalir():
    doc = ezdxf.new()
    msp = doc.modelspace()
    msp.add_line((0, 0), (0, 100), dxfattribs={"layer": "AXIS"})
    msp.add_line((200, 200), (300, 200), dxfattribs={"layer": "AXIS"})
    for center in ((0, 0), (0, 100), (200, 200), (300, 200)):
        msp.add_circle(center, 2, dxfattribs={"layer": "AXIS"})
    msp.add_text("A", dxfattribs={"layer": "AXIS", "height": 1}).dxf.insert = (0, 0)
    msp.add_text("A", dxfattribs={"layer": "AXIS", "height": 1}).dxf.insert = (200, 200)

    result = kaynak_akslari_oku(doc, msp, ["AXIS"], Ayar.olustur("mm"))

    assert result is not None
    assert {(a["yon"], a["etiket"]) for a in result.kaynak_akslar} == {("D", "A"), ("Y", "A")}


def test_mtext_ocs_konumu_wcs_ile_balon_eslestirmesinde_kullanilir():
    doc = ezdxf.new()
    msp = doc.modelspace()
    msp.add_line((100, 0), (100, 100), dxfattribs={"layer": "AXIS"})
    msp.add_circle((100, 0), 2, dxfattribs={"layer": "AXIS"})
    mtext = msp.add_mtext("A", dxfattribs={"layer": "AXIS", "extrusion": (1, 1, 1), "char_height": 1})
    mtext.dxf.insert = mtext.ocs().from_wcs((100, 0, 0))

    result = kaynak_akslari_oku(doc, msp, ["AXIS"], Ayar.olustur("mm"))

    assert result is not None
    assert result.kaynak_akslar[0]["etiket"] == "A"
    assert result.kaynak_akslar[0]["etiket_kaynak_handlelar"] == [mtext.dxf.handle]


def test_ejes_sembol_insertindeki_radyal_cizgiler_aks_sayilmaz_ve_ana_aks_kalir():
    doc = ezdxf.new()
    for name in ("EJES", "EJES-SIMBOLO", "EJES-TEXT"):
        doc.layers.add(name)
    block = doc.blocks.new("in13")
    # Verified source pattern: two concentric rings and four short radial ticks.
    from math import cos, radians, sin
    center = (0, 0)
    block.add_circle(center, 0.28538, dxfattribs={"layer": "EJES-TEXT"})
    block.add_circle(center, 0.20, dxfattribs={"layer": "EJES-TEXT"})
    for angle in (0, 90, 180, 270):
        a = radians(angle)
        start = (center[0] + 0.28538*cos(a), center[1] + 0.28538*sin(a))
        end = (center[0] + 0.37258*cos(a), center[1] + 0.37258*sin(a))
        block.add_line(start, end, dxfattribs={"layer": "EJES-TEXT"})
    first = doc.modelspace().add_blockref("in13", (0, 0), dxfattribs={"layer": "EJES-SIMBOLO"})
    second = doc.modelspace().add_blockref("in13", (100, 0), dxfattribs={"layer": "EJES-SIMBOLO"})
    axis = doc.modelspace().add_line((0, 0), (100, 0), dxfattribs={"layer": "EJES"})
    label_a = doc.modelspace().add_text("A", dxfattribs={"layer": "EJES-TEXT", "height": 0.1})
    label_a.dxf.insert = (0, 0)
    label_b = doc.modelspace().add_text("A", dxfattribs={"layer": "EJES-TEXT", "height": 0.1})
    label_b.dxf.insert = (100, 0)
    child_handles = {entity.dxf.handle for entity in block.query("LINE")}

    result = kaynak_akslari_oku(doc, doc.modelspace(), ["EJES"], Ayar.olustur("m"))

    assert result is not None
    assert len(result.kaynak_akslar) == 1
    source = result.kaynak_akslar[0]
    assert source["kaynak_handlelar"] == [axis.dxf.handle]
    assert source["etiket"] == "A"
    assert source["balon_kaynak_iliskileri"]
    assert {tuple(relation["insert_zinciri"]) for relation in source["balon_kaynak_iliskileri"]} == {
        (first.dxf.handle,), (second.dxf.handle,)
    }
    assert child_handles.isdisjoint(set(source["kaynak_handlelar"]))
    candidates = [candidate for candidate in result.kaynak_aks_adaylari
                  if candidate["durum"] == "AKS_BALON_ISARET_CIZGISI"]
    assert {candidate["kaynak_handle"] for candidate in candidates} == child_handles
    assert {candidate["kaynak_insert_handle"] for candidate in candidates} == {
        first.dxf.handle, second.dxf.handle
    }
    assert label_a.dxf.handle in source["etiket_kaynak_handlelar"]
    assert label_b.dxf.handle in source["etiket_kaynak_handlelar"]


def test_balona_bagli_izole_kisa_parca_kaynak_aks_degil_belirsiz_adaydir():
    doc = ezdxf.new()
    doc.layers.add("Layer1")
    msp = doc.modelspace()
    line = msp.add_line((1, 0), (4, 0), dxfattribs={"layer": "Layer1"})
    circle = msp.add_circle((0, 0), 1, dxfattribs={"layer": "Layer1"})
    label = msp.add_text("B", dxfattribs={"layer": "Layer1", "height": 0.3})
    label.dxf.insert = (0, 0)

    result = kaynak_akslari_oku(doc, msp, ["Layer1"], Ayar.olustur("m"))

    assert result is not None
    assert result.kaynak_akslar == []
    candidate = next(item for item in result.kaynak_aks_adaylari
                     if item["durum"] == "AKS_BALON_BAGLANTILI_PARCA_BELIRSIZ")
    assert candidate["kaynak_handle"] == line.dxf.handle
    assert candidate["balon_handle"] == circle.dxf.handle
    assert candidate["etiket_aday_handlelari"] == [label.dxf.handle]
    assert any(item.kod == "AKS_BALON_PARCA_BELIRSIZ" and item.handle == line.dxf.handle
               for item in result.bulgular)


def test_kismi_kaynak_aks_tahmini_aks_sayisi_ile_karistirilmaz(tmp_path):
    from pafta.kat import KatPaftasi

    doc = ezdxf.new()
    doc.header["$INSUNITS"] = 4
    doc.layers.add("KOLON")
    doc.layers.add("AXIS")
    for x in (100, 900):
        for y in (100, 900):
            doc.modelspace().add_lwpolyline(
                [(x-20,y-20),(x+20,y-20),(x+20,y+20),(x-20,y+20)],
                close=True, dxfattribs={"layer": "KOLON"}
            )
    doc.modelspace().add_line((100, 0), (100, 1000), dxfattribs={"layer": "AXIS"})
    source = tmp_path / "partial.dxf"
    doc.saveas(source)
    kp = KatPaftasi(source, secimler={"KOLON": ["KOLON"], "AKS": ["AXIS"]}, birim_zorla="mm")

    report = kp.aks_uret(tmp_path / "partial-out.dxf")

    assert report.aks_kaynagi == "kaynak"
    assert report.dusey_aks_sayisi == 1 and report.yatay_aks_sayisi == 0
    assert len(report.kaynak_akslar) == 1
    assert report.kaynak_akslar[0]["kaynak_handlelar"]
    assert report.to_dict()["kaynak_aks_adaylari"] == []
    assert report.tahmini_akslar == []


def test_kolon_ve_aks_icin_acikca_paylasilan_katman_aks_adaylarini_belirsiz_tutar(tmp_path):
    from pafta.kat import KatPaftasi

    doc = ezdxf.new()
    doc.header["$INSUNITS"] = 4
    doc.layers.add("COLUMN4")
    doc.layers.add("MIXED")
    for x in (100, 900):
        for y in (100, 900):
            doc.modelspace().add_lwpolyline(
                [(x-20, y-20), (x+20, y-20), (x+20, y+20), (x-20, y+20)],
                close=True, dxfattribs={"layer": "COLUMN4"},
            )
    line = doc.modelspace().add_line((100, 0), (100, 1000), dxfattribs={"layer": "MIXED"})
    for y in (0, 1000):
        doc.modelspace().add_circle((100, y), 2, dxfattribs={"layer": "MIXED"})
    label = doc.modelspace().add_text("A", dxfattribs={"layer": "MIXED", "height": 1})
    label.dxf.insert = (100, 0)
    source = tmp_path / "shared-column-axis-layer.dxf"
    doc.saveas(source)

    report = KatPaftasi(
        source,
        secimler={"KOLON": ["COLUMN4"], "AKS": ["MIXED"], "KIRIS": ["MIXED"]},
        birim_zorla="mm",
    ).aks_uret(tmp_path / "shared-layer-axes.dxf")

    assert report.katmanlar["KOLON"] == ["COLUMN4"]
    assert report.katmanlar["AKS"] == report.katmanlar["KIRIS"] == ["MIXED"]
    assert report.kaynak_akslar == []
    candidate = next(
        item for item in report.kaynak_aks_adaylari
        if item["durum"] == "AKS_KATMANI_ROL_CAKISMASI_BELIRSIZ"
    )
    assert candidate["kaynak_handlelar"] == [line.dxf.handle]
    assert candidate["geometri"] == ([100.0, 0.0], [100.0, 1000.0])
    assert candidate["etiket_aday_handlelari"] == [label.dxf.handle]
    assert any(item.kod == "AKS_KATMANI_ROL_CAKISMASI" for item in report.bulgular)
    assert report.tahmini_akslar


def test_egik_kaynak_geometri_ile_kolon_tahmini_ayri_raporlanir(tmp_path):
    import json
    from pafta.kat import KatPaftasi

    doc = ezdxf.new()
    doc.header["$INSUNITS"] = 4
    doc.layers.add("KOLON")
    doc.layers.add("AXIS")
    for x in (100, 900):
        for y in (100, 900):
            doc.modelspace().add_lwpolyline(
                [(x-20,y-20),(x+20,y-20),(x+20,y+20),(x-20,y+20)],
                close=True, dxfattribs={"layer": "KOLON"}
            )
    line = doc.modelspace().add_line((0, 0), (1000, 1000), dxfattribs={"layer": "AXIS"})
    source = tmp_path / "oblique-only.dxf"
    doc.saveas(source)
    kp = KatPaftasi(source, secimler={"KOLON": ["KOLON"], "AKS": ["AXIS"]}, birim_zorla="mm")

    report = kp.aks_uret(tmp_path / "oblique-out.dxf")

    assert report.aks_kaynagi == "tahmin"
    assert report.kaynak_akslar == []
    assert report.dusey_aks_sayisi > 0 and report.yatay_aks_sayisi > 0
    assert len(report.kaynak_aks_adaylari) == 1
    assert report.kaynak_aks_adaylari[0]["kaynak_handle"] == line.dxf.handle
    assert len(report.tahmini_akslar) == report.dusey_aks_sayisi + report.yatay_aks_sayisi
    assert all(axis["durum"] == "BELIRSIZ" for axis in report.tahmini_akslar)
    assert any(b.kod == "AKS_TAHMIN" for b in report.bulgular)
    payload = json.loads(report.to_json())
    assert payload["aks_kaynagi"] == "tahmin"
    assert payload["kaynak_akslar"] == []
    assert payload["kaynak_aks_adaylari"][0]["durum"] == "EGLI_LINE_DESTEKLENMIYOR"
    assert len(payload["tahmini_akslar"]) == report.dusey_aks_sayisi + report.yatay_aks_sayisi


@pytest.mark.parametrize("unit,scale", [("mm", 10.0), ("cm", 1.0), ("m", 0.01)])
def test_kaynak_aks_parca_birlestirme_birim_olcegiyle_esdegerdir(unit, scale):
    doc = ezdxf.new()
    msp = doc.modelspace()
    x = 100 * scale
    drift = 0.004 * scale
    msp.add_line((x, 0), (x, 50 * scale), dxfattribs={"layer": "AXIS"})
    msp.add_line((x + drift, 50 * scale), (x + drift, 100 * scale), dxfattribs={"layer": "AXIS"})

    result = kaynak_akslari_oku(doc, msp, ["AXIS"], Ayar.olustur(unit))

    assert result is not None
    assert result.dusey_aks_sayisi == 1
    assert len(result.kaynak_akslar[0]["kaynak_handlelar"]) == 2


def test_yakin_kolon_merkezi_tahminleri_mesafeye_gore_birlesmez_ve_kaynagi_tasir():
    doc = ezdxf.new()
    centers = [(10.0, 0.0), (10.0, 100.0), (10.0000005, 200.0), (10.004, 300.0)]
    columns = [
        KolonBilgi(center, 1.0, (center[0], center[1], center[0], center[1]),
                   "POLYLINE", handle=f"A{index}", kaynak_handle=f"A{index}")
        for index, center in enumerate(centers, 1)
    ]

    result = akslari_isle(doc, doc.modelspace(), centers, Ayar.olustur("mm"),
                          duzelt=False, kolonlar=columns)

    vertical = [axis for axis in result.tahmini_akslar if axis["yon"] == "D"]
    assert [axis["koordinat"] for axis in vertical] == [10.0, 10.0000005, 10.004]
    assert [axis["destekleyen_kolon_sayisi"] for axis in vertical] == [2, 1, 1]
    assert vertical[0]["kaynak_handlelar"] == ["A1", "A2"]
    assert vertical[1]["kaynak_handlelar"] == ["A3"]
    assert vertical[2]["kaynak_handlelar"] == ["A4"]
    assert vertical[0]["varsayilan_tam_boy_gorunur"] is True
    assert vertical[1]["varsayilan_tam_boy_gorunur"] is False
    assert vertical[1]["kanit_sinifi"] == "DUSUK_KANITLI_REFERANS"


def test_tek_kolon_tahmini_kiris_ve_olcu_kanitlarini_tanisal_tutar():
    doc = ezdxf.new()
    center = (25.0, 50.0)
    column = KolonBilgi(center, 1.0, (24.0, 49.0, 26.0, 51.0),
                        "POLYLINE", handle="C1", kaynak_handle="C1")
    dimension = doc.modelspace().add_linear_dim(
        base=(25.0, 60.0), p1=(25.0, 40.0), p2=(25.0, 80.0),
        dxfattribs={"layer": "DIM"},
    )
    dimension.render()

    result = akslari_isle(
        doc, doc.modelspace(), [center], Ayar.olustur("cm"), duzelt=False,
        kolonlar=[column],
        kiris_adaylari=[{"aday_id": "B1", "kaynak_handlelar": ["L1", "L2"],
                         "geometri": {"eksen": [[25.0, 0.0], [25.0, 100.0]]}}],
        boyut_nesneleri=list(doc.modelspace().query("DIMENSION")),
    )

    axis = next(axis for axis in result.tahmini_akslar if axis["yon"] == "D")
    assert axis["kaynak_handlelar"] == ["C1"]
    assert axis["kiris_ekseni_kanitlari"][0]["kaynak_handlelar"] == ["L1", "L2"]
    assert axis["olculendirme_kanitlari"][0]["kaynak_handle"] == dimension.dimension.dxf.handle
    assert axis["durum"] == "BELIRSIZ"
    assert axis["varsayilan_tam_boy_gorunur"] is False
