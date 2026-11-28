import ezdxf
import pytest

from pafta.katman import katmanlari_listele, katman_tani
from pafta.isaret import (
    appid_tanimla,
    isaretle,
    ISARET_AKS,
    ISARET_KIRIS_EKSEN,
    ISARET_PERDE_EKSEN,
    ISARET_HATA,
)

ADLAR = [
    "KOLON",
    "SUTUNLAR",
    "COLUMN",
    "KIRIS",
    "BEAM",
    "AKS",
    "GRID",
    "PERDE",
    "SHEAR_WALL",
    "ANTET",
    "TARAMA",
]


@pytest.fixture
def doc():
    d = ezdxf.new()
    for ad in ADLAR:
        d.layers.add(ad)
    return d


def test_katmanlari_listele(doc):
    liste = katmanlari_listele(doc)
    assert "KOLON" in liste
    assert "ANTET" in liste


def test_otomatik_siniflandirma(doc):
    r = katman_tani(doc)

    assert "KOLON" in r.katmanlar["KOLON"]
    assert "SUTUNLAR" in r.katmanlar["KOLON"]
    assert "COLUMN" in r.katmanlar["KOLON"]

    assert "KIRIS" in r.katmanlar["KIRIS"]
    assert "BEAM" in r.katmanlar["KIRIS"]

    assert "AKS" in r.katmanlar["AKS"]
    assert "GRID" in r.katmanlar["AKS"]

    assert "PERDE" in r.katmanlar["PERDE"]
    assert "SHEAR_WALL" in r.katmanlar["PERDE"]

    assert "ANTET" in r.tanimsiz
    assert "TARAMA" in r.tanimsiz


def test_ispanyolca_yapısal_katman_adlari_desteklenir():
    d = ezdxf.new()
    for name in ("VIGAS", "VIGA", "COLUMNAS", "EJES"):
        d.layers.add(name)

    result = katman_tani(d)

    assert "VIGAS" in result.katmanlar["KIRIS"]
    assert "VIGA" in result.katmanlar["KIRIS"]
    assert "COLUMNAS" in result.katmanlar["KOLON"]
    assert "EJES" in result.katmanlar["AKS"]


def test_cadenas_kiris_adayi_olarak_belirsiz_kalir_ve_gorunus_katmani_secilmez():
    d = ezdxf.new()
    for name in ("CADENAS", "VIGAS-CORTE", "VIGAS-LLENA", "KIRIS GOR",
                 "COLUMNAS-CORTE", "COLUMN_DET2", "COLUMNAS-LLENA", "EJES-SIMBOLO"):
        d.layers.add(name)

    result = katman_tani(d)

    assert "CADENAS" not in result.katmanlar["KIRIS"]
    assert "CADENAS" in result.tanimsiz
    assert any(b.kod == "KATMAN_ADAYI_BELIRSIZ" and b.detay["kategori_adayi"] == "KIRIS"
               for b in result.bulgular)
    assert "VIGAS-CORTE" not in result.katmanlar["KIRIS"]
    assert "VIGAS-LLENA" not in result.katmanlar["KIRIS"]
    assert "KIRIS GOR" not in result.katmanlar["KIRIS"]
    assert "COLUMNAS-CORTE" not in result.katmanlar["KOLON"]
    assert "COLUMN_DET2" not in result.katmanlar["KOLON"]
    assert "COLUMNAS-LLENA" not in result.katmanlar["KOLON"]
    assert "EJES-SIMBOLO" not in result.katmanlar["AKS"]
    assert all(any(b.kod == "KATMAN_BAGLAMI_BELIRSIZ" and b.detay["katman"] == name
                   for b in result.bulgular)
               for name in ("VIGAS-CORTE", "VIGAS-LLENA", "KIRIS GOR", "COLUMNAS-CORTE",
                            "COLUMN_DET2", "COLUMNAS-LLENA", "EJES-SIMBOLO"))


def test_belirsiz_cadenas_katmani_kullanici_tarafindan_acikca_secilebilir():
    d = ezdxf.new()
    d.layers.add("CADENAS")

    result = katman_tani(d, {"KIRIS": ["CADENAS"]})

    assert "CADENAS" in result.katmanlar["KIRIS"]


def test_ayni_kaynak_katmani_acik_secimle_birden_fazla_motora_verilebilir():
    d = ezdxf.new()
    d.layers.add("PENC3")
    d.modelspace().add_line((0, 0), (100, 0), dxfattribs={"layer": "PENC3"})

    result = katman_tani(d, {"KIRIS": ["PENC3"], "AKS": ["PENC3"]})

    assert result.katmanlar["KIRIS"] == ["PENC3"]
    assert result.katmanlar["AKS"] == ["PENC3"]
    assert not any(b.kod == "KATMAN_BELIRSIZ" for b in result.bulgular)


def test_aksanli_ispanyolca_gorunus_eki_otomatik_kiris_secimini_engeller():
    d = ezdxf.new()
    d.layers.add("VIGAS-ELEVACIÓN")

    result = katman_tani(d)

    assert "VIGAS-ELEVACIÓN" not in result.katmanlar["KIRIS"]
    assert any(
        b.kod == "KATMAN_BAGLAMI_BELIRSIZ"
        and b.detay["katman"] == "VIGAS-ELEVACIÓN"
        and b.detay["baglam"] == "GORUNUS"
        for b in result.bulgular
    )


def test_yalniz_text_olan_yapisal_adli_katman_geometri_katmani_secilemez():
    d = ezdxf.new()
    d.layers.add("VIGA")
    d.layers.add("VIGAS")
    d.modelspace().add_text("25/40", dxfattribs={"layer": "VIGA", "height": 2})
    d.modelspace().add_line((0, 0), (100, 0), dxfattribs={"layer": "VIGAS"})

    result = katman_tani(d)

    assert "VIGA" not in result.katmanlar["KIRIS"]
    assert "VIGAS" in result.katmanlar["KIRIS"]
    assert any(b.kod == "KATMAN_YALNIZ_ANOTASYON" and b.detay["katman"] == "VIGA"
               for b in result.bulgular)


def test_blok_icindeki_geometri_katmani_yalniz_text_olarak_degerlendirilmez():
    d = ezdxf.new()
    d.layers.add("VIGA")
    d.layers.add("BLOK")
    d.modelspace().add_text("25/40", dxfattribs={"layer": "VIGA", "height": 2})
    block = d.blocks.new("BEAM_BLOCK")
    block.add_line((0, 0), (100, 0), dxfattribs={"layer": "VIGA"})
    d.modelspace().add_blockref("BEAM_BLOCK", (0, 0), dxfattribs={"layer": "BLOK"})

    result = katman_tani(d)

    assert "VIGA" in result.katmanlar["KIRIS"]
    assert not any(b.kod == "KATMAN_YALNIZ_ANOTASYON" and b.detay["katman"] == "VIGA"
                   for b in result.bulgular)


def test_kullanici_secimi_otomatigi_gecersiz_kilar(doc):
    r = katman_tani(doc, {"KOLON": ["ANTET"]})
    assert "ANTET" in r.katmanlar["KOLON"]


def test_olmayan_katman_secilemez(doc):
    with pytest.raises(ValueError):
        katman_tani(doc, {"KOLON": ["OLMAYAN"]})


def test_perde_eksen_katmani_kaynak_perde_sayilmaz(doc):
    doc.layers.add("PERDE_EKSEN")

    r = katman_tani(doc)

    assert "PERDE" in r.katmanlar["PERDE"]
    assert "PERDE_EKSEN" not in r.katmanlar["PERDE"]
    assert "PERDE_EKSEN" in r.tanimsiz


@pytest.mark.parametrize(
    "katman, etiket",
    [
        ("PERDE_EKSEN", ISARET_PERDE_EKSEN),
        ("KIRIS_EKSEN", ISARET_KIRIS_EKSEN),
        ("PAFTA_HATA", ISARET_HATA),
        ("AKS_URETILEN", ISARET_AKS),
    ],
)
def test_program_uretimi_katman_tanimsiz_raporlanmaz(
    doc, katman, etiket
):
    doc.layers.add(katman)
    appid_tanimla(doc)

    entity = doc.modelspace().add_line(
        (0, 0),
        (100, 0),
        dxfattribs={"layer": katman},
    )
    isaretle(entity, etiket)

    sonuc = katman_tani(doc)

    assert katman not in sonuc.tanimsiz


def test_kullanici_nesnesi_olan_uretilmis_katman_tanimsiz_kalir(doc):
    katman = "PERDE_EKSEN"
    doc.layers.add(katman)
    appid_tanimla(doc)

    uretilen = doc.modelspace().add_line(
        (0, 0),
        (100, 0),
        dxfattribs={"layer": katman},
    )
    isaretle(uretilen, ISARET_PERDE_EKSEN)

    # Aynı katmanda kullanıcının işaretsiz nesnesi bulunuyor.
    doc.modelspace().add_line(
        (0, 10),
        (100, 10),
        dxfattribs={"layer": katman},
    )

    sonuc = katman_tani(doc)

    assert katman in sonuc.tanimsiz


def test_bos_uretilmis_katman_tanimsiz_kalir(doc):
    doc.layers.add("PERDE_EKSEN")

    sonuc = katman_tani(doc)

    assert "PERDE_EKSEN" in sonuc.tanimsiz


def test_program_katmani_kullanici_tarafindan_secilebilir(doc):
    katman = "PERDE_EKSEN"
    doc.layers.add(katman)
    appid_tanimla(doc)

    entity = doc.modelspace().add_line(
        (0, 0),
        (100, 0),
        dxfattribs={"layer": katman},
    )
    isaretle(entity, ISARET_PERDE_EKSEN)

    sonuc = katman_tani(doc, {"PERDE": [katman]})

    assert katman in sonuc.katmanlar["PERDE"]
