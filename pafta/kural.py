from ezdxf.enums import TextEntityAlignment

from pafta.birim import CARPAN
from pafta.hata import Bulgu
from pafta.isaret import appid_tanimla, isaretle, uretilenleri_temizle, ISARET_HATA
from pafta.kolon import KolonOlcuDurumu
from pafta.hata import HataKodu

HATA_KATMAN = "PAFTA_HATA"


def tbdy_on_kontrol(kolon_sonuc, ayar) -> list[Bulgu]:
    bulgular: list[Bulgu] = []
    scale = getattr(ayar, "olcek_modeli", None)

    def physical(value):
        return scale.uzunluk_hamdan_fiziksele(value) if scale is not None else value

    for kb in kolon_sonuc.kolonlar:
        if kb.olcu_durumu != KolonOlcuDurumu.KESIN:
            durum = KolonOlcuDurumu(kb.olcu_durumu).value
            yakin_olcu = (
                f" Yaklaşık bbox kısa kenarı: {physical(kb.kisa_kenar):.1f} {ayar.birim}."
                if durum == KolonOlcuDurumu.YAKLASIK.value and kb.kisa_kenar > 0
                else ""
            )
            bulgular.append(
                Bulgu(
                    HataKodu.KOLON_KESIT_OLCUSU_DOGRULANAMADI,
                    "UYARI",
                    f"Kolon ölçüsü {durum} olduğundan minimum kesit kontrolü yapılamadı.{yakin_olcu}",
                    konum=(float(kb.merkez[0]), float(kb.merkez[1])),
                    handle=kb.handle,
                    detay={
                        "olcu_durumu": durum,
                        "yaklasik_kisa_kenar": kb.kisa_kenar if yakin_olcu else None,
                        "olcu_birimi": "HAM_CAD_BIRIMI",
                        "yaklasik_kisa_kenar_fiziksel": physical(kb.kisa_kenar) if yakin_olcu else None,
                        "fiziksel_birim": ayar.birim if yakin_olcu else None,
                    },
                )
            )
            continue
        if kb.kisa_kenar <= 0:
            continue
        if kb.tur == "POLYLINE" and kb.kisa_kenar < ayar.kolon_min_dikdortgen - 1e-6:
            bulgular.append(
                Bulgu(
                    "KOLON_MIN_KESIT",
                    "UYARI",
                    f"Ön tarama: ölçülen dikdörtgen kesit kısa kenarı ({physical(kb.kisa_kenar):.1f} {ayar.birim}), "
                    f"TBDY 2018 7.3.1.1'de yüksek süneklik düzeyli kolonlar için verilen "
                    f"{physical(ayar.kolon_min_dikdortgen):.1f} {ayar.birim} değerinin altında. "
                    "Bu paftadan hükmün uygulanabilirliği belirlenemedi; yönetmelik aykırılığı sonucu değildir.",
                    konum=(float(kb.merkez[0]), float(kb.merkez[1])),
                    handle=kb.handle,
                    detay={"kontrol_turu": "ON_TARAMA", "yonetmelik_referansi": "TBDY 2018 7.3.1.1",
                           "uygulanabilirlik": "DEGERLENDIRILMEDI", "uygunluk_sonucu": "DEGERLENDIRILMEDI"},
                )
            )
        elif kb.tur == "CIRCLE" and kb.kisa_kenar < ayar.kolon_min_dairesel - 1e-6:
            bulgular.append(
                Bulgu(
                    "KOLON_MIN_KESIT",
                    "UYARI",
                    f"Ön tarama: ölçülen dairesel kesit çapı ({physical(kb.kisa_kenar):.1f} {ayar.birim}), "
                    f"TBDY 2018 7.3.1.1'de yüksek süneklik düzeyli kolonlar için verilen "
                    f"{physical(ayar.kolon_min_dairesel):.1f} {ayar.birim} değerinin altında. "
                    "Bu paftadan hükmün uygulanabilirliği belirlenemedi; yönetmelik aykırılığı sonucu değildir.",
                    konum=(float(kb.merkez[0]), float(kb.merkez[1])),
                    handle=kb.handle,
                    detay={"kontrol_turu": "ON_TARAMA", "yonetmelik_referansi": "TBDY 2018 7.3.1.1",
                           "uygulanabilirlik": "DEGERLENDIRILMEDI", "uygunluk_sonucu": "DEGERLENDIRILMEDI"},
                )
            )

    return bulgular


def hatalari_ciz(doc, msp, bulgular: list[Bulgu], ayar) -> int:
    uretilenleri_temizle(msp, etiket=ISARET_HATA)
    appid_tanimla(doc)

    hedefler = [
        b for b in bulgular
        if b.siddet in ("HATA", "UYARI") and b.konum is not None
    ]
    if not hedefler:
        return 0

    if HATA_KATMAN not in doc.layers:
        doc.layers.add(HATA_KATMAN, color=1)

    olcek = getattr(ayar, "olcek_modeli", None)
    c = olcek.ham_birim_per_cm if olcek is not None else CARPAN[ayar.birim]
    yaricap = 25.0 * c
    yazi_h = 10.0 * c
    gorulen = set()
    cizilen = 0

    for b in hedefler:
        x, y = float(b.konum[0]), float(b.konum[1])
        anahtar = (b.kod, round(x, 2), round(y, 2))
        if anahtar in gorulen:
            continue
        gorulen.add(anahtar)

        renk = 1 if b.siddet == "HATA" else 2
        daire = msp.add_circle((x, y), yaricap, dxfattribs={"layer": HATA_KATMAN, "color": renk})
        etiket = msp.add_text(b.kod, height=yazi_h, dxfattribs={"layer": HATA_KATMAN, "color": renk})
        etiket.set_placement((x, y + yaricap * 1.2), align=TextEntityAlignment.BOTTOM_CENTER)

        isaretle(daire, ISARET_HATA)
        isaretle(etiket, ISARET_HATA)
        cizilen += 1

    return cizilen
