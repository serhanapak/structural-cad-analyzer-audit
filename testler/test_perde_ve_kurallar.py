import ezdxf
import pytest
from pafta.isaret import isaretli_mi, ISARET_PERDE_EKSEN
from pafta.kat import KatPaftasi


def test_perde_oran_ve_kalinlik_kontrolu(tmp_path):
    doc = ezdxf.new("AC1015")
    doc.header["$INSUNITS"] = 5
    doc.layers.add("KOLON")
    doc.layers.add("PERDE")
    msp = doc.modelspace()

    msp.add_lwpolyline([(0, 0), (30, 0), (30, 50), (0, 50)], close=True, dxfattribs={"layer": "KOLON"})
    msp.add_lwpolyline([(600, 0), (630, 0), (630, 50), (600, 50)], close=True, dxfattribs={"layer": "KOLON"})

    # Geçerli perde (30x210 cm), oran yetersiz (30x120 cm), kalınlık yetersiz (20x180 cm)
    msp.add_lwpolyline([(100, 0), (310, 0), (310, 30), (100, 30)], close=True, dxfattribs={"layer": "PERDE"})
    msp.add_lwpolyline([(100, 200), (220, 200), (220, 230), (100, 230)], close=True, dxfattribs={"layer": "PERDE"})
    msp.add_lwpolyline([(100, 400), (280, 400), (280, 420), (100, 420)], close=True, dxfattribs={"layer": "PERDE"})

    giris = tmp_path / "perdeli.dxf"
    cikis = tmp_path / "perdeli_cikis.dxf"
    doc.saveas(giris)

    kp = KatPaftasi(giris, birim_zorla="cm")
    rapor = kp.temizle(cikis)

    kodlar = [b.kod for b in rapor.bulgular]
    assert rapor.perde_sayisi == 3
    assert rapor.perde_eksen_sayisi == 3
    assert "PERDE_ORAN_YETERSIZ" in kodlar
    assert "PERDE_KALINLIK_YETERSIZ" in kodlar


def test_min_kolon_kesiti_ve_pafta_hata_katmani(tmp_path):
    doc = ezdxf.new("AC1015")
    doc.header["$INSUNITS"] = 5
    doc.layers.add("KOLON")
    msp = doc.modelspace()

    msp.add_lwpolyline([(0, 0), (25, 0), (25, 50), (0, 50)], close=True, dxfattribs={"layer": "KOLON"})
    msp.add_circle((400, 0), radius=15, dxfattribs={"layer": "KOLON"})

    giris = tmp_path / "kucuk_kolon.dxf"
    cikis = tmp_path / "kucuk_kolon_cikis.dxf"
    doc.saveas(giris)

    kp = KatPaftasi(giris, birim_zorla="cm")
    rapor = kp.temizle(cikis, gorsel_hata=True)
    adet = kp.hatalari_isaretle(cikis)

    assert len([b for b in rapor.bulgular if b.kod == "KOLON_MIN_KESIT"]) == 2
    assert adet == 2

    sonuc_doc = ezdxf.readfile(cikis)
    hata_daireleri = [e for e in sonuc_doc.modelspace().query("CIRCLE") if e.dxf.layer == "PAFTA_HATA"]
    assert len(hata_daireleri) == 2


def test_perde_analizi_tekrar_calistirildiginda_sayilar_artmaz(tmp_path):
    doc = ezdxf.new("AC1015")
    doc.header["$INSUNITS"] = 5

    doc.layers.add("KOLON")
    doc.layers.add("PERDE")

    msp = doc.modelspace()
    msp.add_lwpolyline(
        [(0, 0), (25, 0), (25, 50), (0, 50)],
        close=True,
        dxfattribs={"layer": "KOLON"},
    )
    msp.add_lwpolyline(
        [(100, 0), (310, 0), (310, 30), (100, 30)],
        close=True,
        dxfattribs={"layer": "PERDE"},
    )

    giris = tmp_path / "perde_giris.dxf"
    cikis1 = tmp_path / "perde_cikis_1.dxf"
    cikis2 = tmp_path / "perde_cikis_2.dxf"
    doc.saveas(giris)

    ilk = KatPaftasi(giris, birim_zorla="cm").temizle(cikis1)
    ikinci = KatPaftasi(cikis1, birim_zorla="cm").temizle(cikis2)

    assert ilk.perde_sayisi == 1
    assert ilk.perde_eksen_sayisi == 1
    assert ikinci.perde_sayisi == 1
    assert ikinci.perde_eksen_sayisi == 1

    sonuc = ezdxf.readfile(cikis2)
    uretilen_eksenler = [
        e for e in sonuc.modelspace().query("LINE")
        if isaretli_mi(e, etiket=ISARET_PERDE_EKSEN)
    ]
    assert len(uretilen_eksenler) == 1


def test_insert_icindeki_line_polyline_ve_hatch_perde_motoruna_ulasir():
    """Doğrudan INSERT çocukları dönüşüm sonrası perde adaylarına aktarılmalı."""
    from pafta.birim import Ayar
    from pafta.perde import perdeleri_isle

    doc = ezdxf.new("AC1015")
    doc.layers.add("PERDE")
    block = doc.blocks.new("WALLS")
    poly = block.add_lwpolyline(
        [(0, 0), (30, 0), (30, 180), (0, 180)], close=True,
        dxfattribs={"layer": "0"},
    )
    hatch = block.add_hatch(dxfattribs={"layer": "0"})
    hatch.paths.add_polyline_path(
        [(100, 0), (130, 0), (130, 180), (100, 180)], is_closed=True
    )
    line = block.add_line((200, 0), (200, 180), dxfattribs={"layer": "0"})
    ins = doc.modelspace().add_blockref(
        "WALLS", (1000, 2000), dxfattribs={"layer": "PERDE", "xscale": -1, "yscale": 1, "rotation": 90}
    )

    result = perdeleri_isle(doc, doc.modelspace(), ["PERDE"], Ayar.olustur("cm"), duzelt=False)

    assert len(result.perdeler) == 3
    assert {p.kaynak_handle for p in result.perdeler} == {poly.dxf.handle, hatch.dxf.handle, line.dxf.handle}
    assert all(p.insert_zinciri == (ins.dxf.handle,) for p in result.perdeler)
    assert all(p.kaynak_insert_handle == ins.dxf.handle for p in result.perdeler)
    assert all(p.yerlesim_kimligi == "" for p in result.perdeler)
    hatch_result = next(p for p in result.perdeler if p.kaynak_handle == hatch.dxf.handle)
    assert hatch_result.geometri_dogrulandi
    assert hatch_result.merkez == pytest.approx((910, 1885))
    assert (hatch_result.kalinlik, hatch_result.uzunluk) == pytest.approx((30, 180))


def test_insert_perde_adayi_ayni_kolon_geometrisini_iki_dikey_kayit_yapmaz(tmp_path):
    doc = ezdxf.new("AC1015")
    doc.layers.add("KOLON")
    doc.layers.add("PERDE")
    boundary = [(0, 0), (30, 0), (30, 180), (0, 180)]
    doc.modelspace().add_lwpolyline(boundary, close=True, dxfattribs={"layer": "KOLON"})
    block = doc.blocks.new("WALL_HATCH")
    hatch = block.add_hatch(dxfattribs={"layer": "PERDE"})
    hatch.paths.add_polyline_path(boundary, is_closed=True)
    doc.modelspace().add_blockref("WALL_HATCH", (0, 0), dxfattribs={"layer": "0"})
    source_handle = hatch.dxf.handle
    path = tmp_path / "same_wall_column.dxf"
    doc.saveas(path)

    report = KatPaftasi(
        path, secimler={"KOLON": ["KOLON"], "PERDE": ["PERDE"]}, birim_zorla="cm"
    ).temizle(tmp_path / "same_wall_column_out.dxf")

    assert report.kolon_sayisi == 1
    assert report.perde_sayisi == 1
    assert len(report.dikey_elemanlar) == 1
    assert report.dikey_elemanlar[0]["sinif"] == "SINIRDA_BELIRSIZ"
    assert report.tekil_dikey_geometri_adedi == 1
    data = report.to_dict()
    assert data["kolon_sayisi"] == 1 and data["perde_sayisi"] == 1
    assert data["tekil_dikey_geometri_adedi"] == 1
    console = report.konsol_raporu()
    assert "motor aday sayaçları: kolon=1 | perde=1" in console
    assert "tekil dikey geometri: 1 aday" in console
    assert "kesin yapı elemanı adedi değildir" in console


def test_ayni_merkezde_farkli_kolon_ve_perde_sinirlari_birlesmez(tmp_path):
    doc = ezdxf.new("AC1015")
    doc.layers.add("KOLON")
    doc.layers.add("PERDE")
    doc.modelspace().add_lwpolyline([(0, 0), (30, 0), (30, 180), (0, 180)], close=True, dxfattribs={"layer": "KOLON"})
    block = doc.blocks.new("DIFFERENT_WALL")
    hatch = block.add_hatch(dxfattribs={"layer": "PERDE"})
    hatch.paths.add_polyline_path([(5, 0), (25, 0), (25, 180), (5, 180)], is_closed=True)
    doc.modelspace().add_blockref("DIFFERENT_WALL", (0, 0), dxfattribs={"layer": "0"})
    path = tmp_path / "different_same_center.dxf"
    doc.saveas(path)

    report = KatPaftasi(
        path, secimler={"KOLON": ["KOLON"], "PERDE": ["PERDE"]}, birim_zorla="cm"
    ).temizle(tmp_path / "different_same_center_out.dxf")

    assert len(report.dikey_elemanlar) == 2
    assert {round(e["kisa_kenar"], 3) for e in report.dikey_elemanlar} == {20, 30}
    assert report.tekil_dikey_geometri_adedi == 2


def test_insert_egik_hatch_geometrisi_sessizce_sayilmaz_uyari_uretir():
    from pafta.birim import Ayar
    from pafta.perde import perdeleri_isle

    doc = ezdxf.new("AC1015")
    doc.layers.add("PERDE")
    block = doc.blocks.new("OBLIQUE")
    hatch = block.add_hatch(dxfattribs={"layer": "PERDE", "extrusion": (0, 0.6, 0.8)})
    hatch.paths.add_polyline_path([(0, 0), (30, 0), (30, 180), (0, 180)], is_closed=True)
    doc.modelspace().add_blockref("OBLIQUE", (0, 0), dxfattribs={"layer": "0"})

    result = perdeleri_isle(doc, doc.modelspace(), ["PERDE"], Ayar.olustur("cm"), duzelt=False)

    assert result.perdeler == []
    assert any(b.kod == "PERDE_HATCH_GECERSIZ" and b.handle == hatch.dxf.handle for b in result.bulgular)


def test_ic_ice_ve_xclipli_perde_insertleri_uyari_ile_disarida_kalir():
    from ezdxf.xclip import XClip
    from pafta.birim import Ayar
    from pafta.perde import perdeleri_isle

    doc = ezdxf.new("AC1015")
    doc.layers.add("PERDE")
    leaf = doc.blocks.new("WALL_LEAF")
    leaf.add_lwpolyline([(0, 0), (30, 0), (30, 180), (0, 180)], close=True, dxfattribs={"layer": "PERDE"})
    nested = doc.blocks.new("WALL_NESTED")
    nested.add_blockref("WALL_LEAF", (0, 0), dxfattribs={"layer": "PERDE"})
    doc.modelspace().add_blockref("WALL_NESTED", (0, 0), dxfattribs={"layer": "0"})
    clipped = doc.modelspace().add_blockref("WALL_LEAF", (500, 0), dxfattribs={"layer": "0"})
    XClip(clipped).set_block_clipping_path([(0, 0), (100, 0), (100, 100), (0, 100)])

    result = perdeleri_isle(doc, doc.modelspace(), ["PERDE"], Ayar.olustur("cm"), duzelt=False)

    assert result.perdeler == []
    codes = {b.kod for b in result.bulgular}
    assert "PERDE_IC_ICE_INSERT_DESTEKLENMIYOR" in codes
    assert "PERDE_INSERT_XCLIP_DESTEKLENMIYOR" in codes


def test_minsert_perde_kaynak_kimligi_her_yerlesimde_ayri():
    from pafta.birim import Ayar
    from pafta.perde import perdeleri_isle

    doc = ezdxf.new("AC1015")
    doc.layers.add("PERDE")
    block = doc.blocks.new("M_WALL")
    child = block.add_hatch(dxfattribs={"layer": "PERDE"})
    child.paths.add_polyline_path([(0, 0), (20, 0), (20, 160), (0, 160)], is_closed=True)
    insert = doc.modelspace().add_blockref(
        "M_WALL", (100, 200), dxfattribs={"layer": "0", "row_count": 2,
        "column_count": 3, "row_spacing": 300, "column_spacing": 400},
    )

    result = perdeleri_isle(doc, doc.modelspace(), ["PERDE"], Ayar.olustur("cm"), duzelt=False)

    assert len(result.perdeler) == 6
    assert {p.kaynak_handle for p in result.perdeler} == {child.dxf.handle}
    assert {p.kaynak_insert_handle for p in result.perdeler} == {insert.dxf.handle}
    assert {p.yerlesim_kimligi for p in result.perdeler} == {
        "r1:c1", "r1:c2", "r1:c3", "r2:c1", "r2:c2", "r2:c3",
    }
    assert all(p.insert_zinciri == (insert.dxf.handle,) for p in result.perdeler)


def test_es_geometri_dedupe_korurken_tum_insert_kaynaklarini_saklar():
    from pafta.birim import Ayar
    from pafta.perde import perdeleri_isle

    doc = ezdxf.new("AC1015")
    doc.layers.add("PERDE")
    block = doc.blocks.new("DUP_WALL")
    child = block.add_lwpolyline(
        [(0, 0), (20, 0), (20, 160), (0, 160)], close=True,
        dxfattribs={"layer": "PERDE"},
    )
    first = doc.modelspace().add_blockref("DUP_WALL", (0, 0), dxfattribs={"layer": "0"})
    second = doc.modelspace().add_blockref("DUP_WALL", (0, 0), dxfattribs={"layer": "0"})

    result = perdeleri_isle(doc, doc.modelspace(), ["PERDE"], Ayar.olustur("cm"), duzelt=False)

    assert len(result.perdeler) == 1
    assert result.perdeler[0].kaynak_handle == child.dxf.handle
    assert {x["ebeveyn_insert_handle"] for x in result.perdeler[0].kaynak_iliskileri} == {
        first.dxf.handle, second.dxf.handle,
    }


def test_bolge_raporu_ozgun_insert_zinciri_ve_json_kimligini_korur(tmp_path):
    import json

    doc = ezdxf.new("AC1015")
    doc.layers.add("PERDE")
    block = doc.blocks.new("REGION_WALL")
    child = block.add_hatch(dxfattribs={"layer": "PERDE"})
    child.paths.add_polyline_path([(0, 0), (20, 0), (20, 160), (0, 160)], is_closed=True)
    insert = doc.modelspace().add_blockref("REGION_WALL", (100, 200), dxfattribs={"layer": "PERDE"})
    source = tmp_path / "region_trace.dxf"
    doc.saveas(source)

    kp = KatPaftasi(
        source, secimler={"PERDE": ["PERDE"]},
        birim_zorla="cm", analiz_bolgesi=(0, 0, 500, 500),
    )
    report = kp.temizle(tmp_path / "region_trace_out.dxf")
    item = report.dikey_elemanlar[0]

    assert report.perde_sayisi == 1
    assert item["handle"] == child.dxf.handle
    assert item["kaynak_handle"] == child.dxf.handle
    assert item["kaynak_insert_handle"] == insert.dxf.handle
    assert item["insert_zinciri"] == [insert.dxf.handle]
    assert item["yerlesim_kimligi"] == ""
    data = json.loads(report.to_json())
    assert data["dikey_elemanlar"][0]["kaynak_insert_handle"] == insert.dxf.handle
    assert "sinif" in data["dikey_elemanlar"][0] and "birim_guveni" in data["dikey_elemanlar"][0]


def test_bolge_izolasyonu_minsert_kaynak_yerlesimlerini_korur(tmp_path):
    doc=ezdxf.new("AC1015"); doc.layers.add("PERDE")
    block=doc.blocks.new("REGION_ARRAY_WALL")
    child=block.add_hatch(dxfattribs={"layer":"PERDE"})
    child.paths.add_polyline_path([(0,0),(20,0),(20,160),(0,160)],is_closed=True)
    insert=doc.modelspace().add_blockref("REGION_ARRAY_WALL",(100,100),dxfattribs={
        "layer":"PERDE","row_count":2,"column_count":3,"row_spacing":300,"column_spacing":300,
    })
    source=tmp_path/"region_array.dxf"; doc.saveas(source)
    report=KatPaftasi(source,secimler={"PERDE":["PERDE"]},birim_zorla="cm",
                      analiz_bolgesi=(0,0,1000,800)).temizle(tmp_path/"region_array_out.dxf")

    assert report.perde_sayisi == 6
    assert report.tekil_dikey_geometri_adedi == 6
    assert {x["handle"] for x in report.dikey_elemanlar} == {child.dxf.handle}
    assert {x["kaynak_insert_handle"] for x in report.dikey_elemanlar} == {insert.dxf.handle}
    assert {x["yerlesim_kimligi"] for x in report.dikey_elemanlar} == {
        "r1:c1","r1:c2","r1:c3","r2:c1","r2:c2","r2:c3",
    }
    assert all(x["insert_zinciri"] == [insert.dxf.handle] for x in report.dikey_elemanlar)
    source_records=[x for x in report.bolge_nesneleri["izlenebilirlik"] if x["kaynak_handle"] == child.dxf.handle]
    assert {x["yerlesim_kimligi"] for x in source_records} == {
        "r1:c1","r1:c2","r1:c3","r2:c1","r2:c2","r2:c3",
    }
