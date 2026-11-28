import math

import ezdxf
import pytest

from pafta.birim import BirimBelirsizHatasi, OlcekModeli
from pafta.kalibrasyon import KalibrasyonReferansi, kalibrasyon_hesapla
from pafta.kat import KatPaftasi
from pafta.kiris import _kesit_notu_kaniti


def ref(a, b, physical, unit="cm", source="synthetic", uncertainty=None, ref_id=None):
    return KalibrasyonReferansi(a, b, physical, unit, source, uncertainty, ref_id)


def test_standart_olcek_tek_referans_olarak_saklanir_ve_donusum_yonunu_dogrular():
    result = kalibrasyon_hesapla([ref((0, 0), (100, 0), 100)], "cm")

    assert result.durum == "TEK_REFERANS"
    assert result.bagimsiz_referans_adedi == 1
    assert result.olcek_modeli == OlcekModeli.acik_kalibrasyon("cm", 1)
    assert result.olcek_modeli.uzunluk_hamdan_fiziksele(100) == pytest.approx(100)
    assert result.referanslar[0].kaynak == "synthetic"


def test_birden_cok_referans_tutarlilik_araligiyla_dogrulanir():
    result = kalibrasyon_hesapla([
        ref((0, 0), (25, 0), 10, uncertainty=0.1, source="dimension-A"),
        ref((0, 50), (100, 50), 40, uncertainty=0.2, source="dimension-B"),
    ], "cm")

    assert result.durum == "COKLU_REFERANS_TUTARLI"
    assert result.bagimsiz_referans_adedi == 2
    # The chosen point is the midpoint of the common uncertainty interval,
    # which need not equal either nominal ratio exactly.
    assert 2.49 <= result.olcek_modeli.ham_birim_per_birim <= 2.51
    assert result.tutarlilik_toleransi is not None
    assert "mühendislik toleransı değildir" in result.tolerans_gerekcesi
    assert [r.belirsizlik for r in result.referanslar] == [0.1, 0.2]


def test_cok_farkli_ozel_olcekte_1_ham_birim_5000_cm_ornegi():
    result = kalibrasyon_hesapla([
        ref((0, 0), (1, 0), 5000, source="synthetic-A"),
        ref((10, 0), (12, 0), 10000, source="synthetic-B"),
    ], "cm")

    assert result.durum == "COKLU_REFERANS_TUTARLI"
    assert result.olcek_modeli.ham_birim_per_birim == pytest.approx(0.0002)
    assert result.olcek_modeli.uzunluk_hamdan_fiziksele(1) == pytest.approx(5000)


def test_celiskili_referanslar_olcek_modeli_uretmez():
    result = kalibrasyon_hesapla([
        ref((0, 0), (100, 0), 10),
        ref((0, 20), (100, 20), 20),
    ], "cm")

    assert result.durum == "CELISKILI_REFERANS"
    assert result.olcek_modeli is None


def test_ters_yonlu_ayni_wcs_referansi_bagimsiz_kanit_sayilmaz():
    first = ref((0, 0), (100, 0), 50, source="first transcription")
    repeated = ref((100, 0), (0, 0), 50, source="repeated transcription")
    result = kalibrasyon_hesapla([first, repeated], "cm")

    assert result.durum == "TEK_REFERANS"
    assert result.bagimsiz_referans_adedi == 1
    assert result.tekrar_adedi == 1


def test_tekrar_kaydin_celiskili_degeri_kalibrasyonu_engeller():
    result = kalibrasyon_hesapla([
        ref((0, 0), (100, 0), 50),
        ref((0, 0), (100, 0), 25, source="same geometry, conflicting transcription"),
    ], "cm")
    assert result.durum == "CELISKILI_REFERANS"
    assert result.olcek_modeli is None


def test_ayni_referans_kimligi_farkli_kayitlarda_yinelenmis_sayilir():
    result = kalibrasyon_hesapla([
        ref((0, 0), (100, 0), 50, ref_id="dimension-1"),
        ref((0, 0), (200, 0), 100, ref_id="dimension-1"),
    ], "cm")
    assert result.bagimsiz_referans_adedi == 1
    assert result.tekrar_adedi == 1
    assert result.durum == "TEK_REFERANS"


def test_yetersiz_ve_gecersiz_olcek_araliklari_guvenli_sekilde_ele_alinir():
    empty = kalibrasyon_hesapla([], "mm")
    assert empty.durum == "YETERSIZ_KANIT"
    assert empty.olcek_modeli is None

    for bad in (
        ref((0, 0), (0, 0), 10),
        ref((0, 0), (1, 0), 0),
        ref((0, 0), (1, 0), -1),
        ref((0, 0), (1, 0), math.nan),
        ref((0, 0), (1, 0), math.inf),
        ref((0, 0), (1, 0), 10, uncertainty=-1),
        ref((0, 0), (1, 0), 10, uncertainty=10),
        ref((0, 0, 0), (1, 0), 10),
        ref((0, math.inf), (1, 0), 10),
    ):
        with pytest.raises(ValueError):
            kalibrasyon_hesapla([bad], "cm")


def test_birimler_hedef_birime_normalize_edilir_ve_bilinmeyen_birim_reddedilir():
    result = kalibrasyon_hesapla([
        ref((0, 0), (100, 0), 100, unit="mm"),
        ref((0, 100), (100, 100), 10, unit="cm"),
    ], "cm")
    assert result.durum == "COKLU_REFERANS_TUTARLI"
    assert result.olcek_modeli.ham_birim_per_birim == pytest.approx(10)

    with pytest.raises(ValueError, match="Desteklenmeyen"):
        kalibrasyon_hesapla([ref((0, 0), (1, 0), 1, unit="inch")], "cm")
    with pytest.raises(ValueError, match="hedef birim"):
        kalibrasyon_hesapla([], "inch")


def test_cok_buyuk_ve_cok_kucuk_katsayilar_olcek_modelinde_reddedilir():
    for value in (1e-300, 1e300):
        with pytest.raises(ValueError, match="temsil edilebilir"):
            OlcekModeli.acik_kalibrasyon("cm", value)


def test_kat_analizi_ham_ve_fiziksel_olculeri_ayirir_ve_kalibrasyonu_raporlar(tmp_path):
    doc = ezdxf.new("R2018")
    doc.header["$INSUNITS"] = 4  # Metadata deliberately conflicts with explicit cm calibration.
    doc.layers.add("COLS")
    doc.layers.add("BEAM3")
    doc.modelspace().add_lwpolyline(
        [(0, 0), (4000, 0), (4000, 6000), (0, 6000)],
        close=True, dxfattribs={"layer": "COLS"},
    )
    doc.modelspace().add_line((10000, 0), (20000, 0), dxfattribs={"layer": "BEAM3"})
    doc.modelspace().add_line((10000, 4000), (20000, 4000), dxfattribs={"layer": "BEAM3"})
    doc.modelspace().add_text("KZ01 (40/60)", dxfattribs={"layer": "BEAM3", "height": 200}) \
        .set_placement((15000, 2000))
    source = tmp_path / "synthetic_custom_scale.dxf"
    output = tmp_path / "synthetic_custom_scale_output.dxf"
    doc.saveas(source)
    calibration = kalibrasyon_hesapla([
        ref((0, 10000), (100, 10000), 1, source="independent synthetic reference")
    ], "cm")

    with KatPaftasi(source, secimler={"KOLON": ["COLS"], "KIRIS": ["BEAM3"]},
                    analiz_bolgesi=(-1, -1, 21000, 8000),
                    kalibrasyon_sonucu=calibration) as drawing:
        report = drawing.temizle(output)

    candidate = report.dikey_elemanlar[0]
    assert candidate["kisa_kenar"] == pytest.approx(4000)  # Legacy field remains raw.
    assert candidate["uzun_kenar"] == pytest.approx(6000)
    assert candidate["olcu_birimi"] == "HAM_CAD_BIRIMI"
    assert candidate["fiziksel_olculer"] == {
        "kisa_kenar": pytest.approx(40),
        "uzun_kenar": pytest.approx(60),
        "birim": "cm",
    }
    assert report.geometrik_olcu_birimi == "HAM_CAD_BIRIMI"
    assert report.olcek_ham_birim_per_birim == pytest.approx(100)
    assert report.birim_secim_kaynagi == "KULLANICI_KALIBRASYONU"
    assert report.birim_durumu.startswith("KALIBRASYON_TEK_REFERANS")
    assert any(b.kod == "BIRIM_KALIBRASYON_METADATA_CELISKISI" for b in report.bulgular)
    beam = next(item for item in report.kiris_adaylari
                if item["kanitlar"]["kaynak_etiket"].get("durum") == "KAYNAKTA_ESLESTI")
    section_evidence = beam["kanitlar"]["kesit_notu"]
    assert section_evidence["geometrik_genislik_ham"] == pytest.approx(4000)
    assert section_evidence["geometrik_genislik"] == pytest.approx(40)
    assert section_evidence["karsilastirma_birimi"] == "cm"
    assert section_evidence["durum"] == "SAYISAL_TAM_UYUM"
    parsed = report.to_dict()
    assert parsed["dikey_elemanlar"][0]["kisa_kenar"] == pytest.approx(4000)
    assert parsed["dikey_elemanlar"][0]["fiziksel_olculer"]["kisa_kenar"] == pytest.approx(40)
    assert "ham CAD birimi" in report.konsol_raporu()
    axis_report = KatPaftasi(
        source, secimler={"KOLON": ["COLS"], "KIRIS": ["BEAM3"]},
        analiz_bolgesi=(-1, -1, 21000, 8000),
        kalibrasyon_sonucu=calibration,
    ).aks_uret(tmp_path / "synthetic_custom_scale_axes.dxf")
    assert axis_report.olcek_ham_birim_per_birim == pytest.approx(100)
    assert axis_report.geometrik_olcu_birimi == "HAM_CAD_BIRIMI"
    assert axis_report.birim_secim_kaynagi == "KULLANICI_KALIBRASYONU"


def test_celiskili_kalibrasyon_katpaftasi_analizini_baslatmadan_durdurur(tmp_path):
    conflict = kalibrasyon_hesapla([
        ref((0, 0), (100, 0), 10, source="synthetic A"),
        ref((0, 10), (100, 10), 20, source="synthetic B"),
    ], "cm")
    missing_source = tmp_path / "must_not_be_read.dxf"
    with pytest.raises(BirimBelirsizHatasi, match="Kalibrasyon.*analiz yapılmadı"):
        KatPaftasi(missing_source, kalibrasyon_sonucu=conflict)


def test_kiris_kesit_notu_ozel_olcekte_fiziksel_genislik_ile_karsilastirilir():
    model = OlcekModeli.acik_kalibrasyon("cm", 100)
    evidence = _kesit_notu_kaniti(
        {"kesit_notu": (40.0, 60.0), "kesit_notu_onbasamak": 0},
        geometric_width=4000,
        olcek_modeli=model,
    )
    assert evidence["durum"] == "SAYISAL_TAM_UYUM"
    assert evidence["geometrik_genislik_ham"] == pytest.approx(4000)
    assert evidence["geometrik_genislik"] == pytest.approx(40)
    assert evidence["geometrik_olcu_birimi"] == "HAM_CAD_BIRIMI"
    assert evidence["karsilastirma_birimi"] == "cm"
