import math

import ezdxf
import pytest

from pafta.birim import Ayar, CARPAN, OlcekModeli
from pafta.hata import Bulgu
from pafta.kolon import KolonOlcuDurumu, kolonlari_isle
from pafta.kural import hatalari_ciz
from pafta.perde import perdeleri_isle
from pafta.kiris import kirisleri_isle
from pafta.aks import kaynak_akslari_oku


def test_standart_ayar_car_carpan_ve_esik_degerlerini_korur():
    expected = {
        "mm": (10.0, 50.0, 100.0, 800.0, 600.0, 100.0, 300.0, 350.0, 250.0, 6.0),
        "cm": (1.0, 5.0, 10.0, 80.0, 60.0, 10.0, 30.0, 35.0, 25.0, 6.0),
        "m": (0.01, 0.05, 0.1, 0.8, 0.6, 0.1, 0.3, 0.35, 0.25, 6.0),
    }
    assert CARPAN == {"mm": 10.0, "cm": 1.0, "m": 0.01}
    for unit, values in expected.items():
        settings = Ayar.olustur(unit)
        assert settings.olcek_modeli == OlcekModeli.standart(unit)
        assert (
            settings.tol_uc,
            settings.tol_aks,
            settings.kiris_en_min,
            settings.kiris_en_max,
            settings.yuz_max,
            settings.tol_eksen,
            settings.kolon_min_dikdortgen,
            settings.kolon_min_dairesel,
            settings.perde_min_kalinlik,
            settings.perde_min_oran,
        ) == pytest.approx(values)


def test_olcek_modeli_uzunluk_alan_ve_orani_boyutlarina_gore_donusturur():
    scale = OlcekModeli.acik_kalibrasyon("cm", 37.5)

    assert scale.uzunluk_hamdan_fiziksele(750) == pytest.approx(20)
    assert scale.uzunluk_hamdan_fiziksele(750, "mm") == pytest.approx(200)
    assert scale.uzunluk_fizikseldan_hama(20) == pytest.approx(750)
    assert scale.uzunluk_fizikseldan_hama(200, "mm") == pytest.approx(750)
    assert scale.alan_hamdan_fiziksele(750**2) == pytest.approx(20**2)
    assert scale.alan_fizikseldan_hama(20**2) == pytest.approx(750**2)
    assert scale.oran_boyutsuz(1.5) == 1.5


def test_gecersiz_olcek_katsayilari_reddedilir():
    for coefficient in (0, -1, math.nan, math.inf, -math.inf):
        with pytest.raises(ValueError, match="sonlu ve pozitif"):
            OlcekModeli.acik_kalibrasyon("cm", coefficient)


def test_ayar_ile_olcek_modeli_fiziksel_birimleri_eslesmelidir():
    scale = OlcekModeli.acik_kalibrasyon("mm", 25)
    with pytest.raises(ValueError, match="aynı olmalıdır"):
        Ayar.olustur("cm", scale)


def test_aynı_fiziksel_kolon_geometrisi_farkli_ham_olceklerde_esdegerdir():
    outcomes = []
    for raw_per_cm in (1.0, 10.0, 0.25):
        doc = ezdxf.new()
        msp = doc.modelspace()
        scale = OlcekModeli.acik_kalibrasyon("cm", raw_per_cm)
        for x_cm, y_cm in ((0, 0), (200, 0), (0, 200), (200, 200)):
            x, y = x_cm * raw_per_cm, y_cm * raw_per_cm
            width, height = 40 * raw_per_cm, 60 * raw_per_cm
            msp.add_lwpolyline(
                [(x, y), (x + width, y), (x + width, y + height), (x, y + height)],
                close=True,
                dxfattribs={"layer": "COLUMN"},
            )

        result = kolonlari_isle(doc, msp, ["COLUMN"], Ayar.olustur("cm", scale), duzelt=False)
        assert len(result.kolonlar) == 4
        assert all(column.olcu_durumu == KolonOlcuDurumu.KESIN for column in result.kolonlar)
        outcomes.append(sorted((
            round(scale.uzunluk_hamdan_fiziksele(column.kisa_kenar), 8),
            round(scale.uzunluk_hamdan_fiziksele(column.uzun_kenar), 8),
            round(scale.alan_hamdan_fiziksele(column.alan), 8),
        ) for column in result.kolonlar))

    assert outcomes[0] == outcomes[1] == outcomes[2]
    assert outcomes[0] == [(40.0, 60.0, 2400.0)] * 4


def test_hata_isaretlerinin_boyutu_olcek_modelini_kullanir():
    doc = ezdxf.new()
    msp = doc.modelspace()
    scale = OlcekModeli.acik_kalibrasyon("cm", 37.5)
    settings = Ayar.olustur("cm", scale)
    finding = Bulgu("SYNTHETIC", "UYARI", "Synthetic marker", konum=(100, 200))

    assert hatalari_ciz(doc, msp, [finding], settings) == 1
    marker = next(iter(msp.query('CIRCLE[layer=="PAFTA_HATA"]')))
    label = next(iter(msp.query('TEXT[layer=="PAFTA_HATA"]')))
    assert marker.dxf.radius == pytest.approx(25 * scale.ham_birim_per_cm)
    assert label.dxf.height == pytest.approx(10 * scale.ham_birim_per_cm)


def test_yapisal_motorlar_ayni_fiziksel_cizimde_farkli_ham_olceklerde_esdegerdir():
    summaries = []
    for raw_per_cm in (1.0, 10.0, 0.25):
        doc = ezdxf.new()
        msp = doc.modelspace()
        scale = OlcekModeli.acik_kalibrasyon("cm", raw_per_cm)
        settings = Ayar.olustur("cm", scale)

        for x_cm, y_cm in ((0, 0), (200, 0), (0, 200), (200, 200)):
            x, y = x_cm * raw_per_cm, y_cm * raw_per_cm
            width, height = 40 * raw_per_cm, 60 * raw_per_cm
            msp.add_lwpolyline(
                [(x, y), (x + width, y), (x + width, y + height), (x, y + height)],
                close=True,
                dxfattribs={"layer": "COLUMN"},
            )
        msp.add_lwpolyline(
            [(1000*raw_per_cm, 0), (1030*raw_per_cm, 0),
             (1030*raw_per_cm, 210*raw_per_cm), (1000*raw_per_cm, 210*raw_per_cm)],
            close=True,
            dxfattribs={"layer": "WALL"},
        )
        msp.add_line((0, 600*raw_per_cm), (400*raw_per_cm, 600*raw_per_cm), dxfattribs={"layer": "BEAM"})
        msp.add_line((0, 625*raw_per_cm), (400*raw_per_cm, 625*raw_per_cm), dxfattribs={"layer": "BEAM"})
        for start, end in (
            ((0, 0), (0, 400)), ((400, 0), (400, 400)),
            ((0, 0), (400, 0)), ((0, 400), (400, 400)),
        ):
            msp.add_line(
                (start[0]*raw_per_cm, start[1]*raw_per_cm),
                (end[0]*raw_per_cm, end[1]*raw_per_cm),
                dxfattribs={"layer": "AXIS"},
            )

        columns = kolonlari_isle(doc, msp, ["COLUMN"], settings, duzelt=False)
        walls = perdeleri_isle(doc, msp, ["WALL"], settings, duzelt=False)
        beams = kirisleri_isle(doc, msp, ["BEAM"], [], settings, duzelt=False)
        axes = kaynak_akslari_oku(doc, msp, ["AXIS"], settings)

        summaries.append((
            len(columns.kolonlar),
            tuple(sorted((
                round(scale.uzunluk_hamdan_fiziksele(column.kisa_kenar), 8),
                round(scale.uzunluk_hamdan_fiziksele(column.uzun_kenar), 8),
            ) for column in columns.kolonlar)),
            len(walls.perdeler),
            len(beams.eksenler),
            axes.dusey_aks_sayisi,
            axes.yatay_aks_sayisi,
        ))

    assert summaries[0] == summaries[1] == summaries[2]
    assert summaries[0][0] == 4
    assert summaries[0][1] == ((40.0, 60.0),) * 4
    assert summaries[0][2:] == (1, 1, 2, 2)
