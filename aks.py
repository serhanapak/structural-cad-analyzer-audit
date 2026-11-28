import sys
import argparse
from collections import Counter
from pathlib import Path

from pafta.kat import KatPaftasi
from pafta.birim import BirimBelirsizHatasi
from pafta.dwg_okuyucu import DwgDonusumHatasi
from pafta.rapor import AnalizRaporu
from ortak import harf


def aks_uret(
    giris: str = "temiz_kat.dxf",
    cikis: str = "aks_kat.dxf",
    json_cikti: bool = False,
    katman_secimleri: dict | None = None,
    birim: str | None = None,
    analiz_bolgesi=None,
    dwg_okuyucu: str | None = None,
) -> AnalizRaporu:
    """
    DXF dosyasındaki kolon merkezlerinden düşey ve yatay aks çizgileri,
    balonları ve aks yazılarını türetir.
    """
    pafta = KatPaftasi(giris, secimler=katman_secimleri, birim_zorla=birim, analiz_bolgesi=analiz_bolgesi, dwg_okuyucu=dwg_okuyucu)
    rapor = pafta.aks_uret(cikis)

    if json_cikti:
        print(rapor.to_json())
    else:
        bos = rapor.bos_aks_kesisimi
        dx = rapor.dusey_aks_sayisi
        dy = rapor.yatay_aks_sayisi
        kaynak_akslar = (
            getattr(rapor, "kaynak_akslar", [])
            if getattr(rapor, "aks_kaynagi", "tahmin") == "kaynak"
            else []
        )

        if kaynak_akslar:
            def kaynak_aks_satiri(yon):
                eksenler = sorted(
                    (a for a in kaynak_akslar if a.get("yon") == yon),
                    key=lambda a: a.get("koordinat", 0.0),
                )
                return ", ".join(
                    f"{a.get('etiket') or 'BELIRSIZ'}@{a.get('koordinat', 0.0):.3f}"
                    for a in eksenler
                ) or "yok"

            xs_kaynak = sorted({a["koordinat"] for a in kaynak_akslar if a.get("yon") == "D"})
            ys_kaynak = sorted({a["koordinat"] for a in kaynak_akslar if a.get("yon") == "Y"})
            aciklik_x = [round(b - a, 1) for a, b in zip(xs_kaynak, xs_kaynak[1:])]
            aciklik_y = [round(b - a, 1) for a, b in zip(ys_kaynak, ys_kaynak[1:])]
            print(f"aks      : {dx} düşey, {dy} yatay | kaynak geometri")
            print("kaynak düşey akslar:", kaynak_aks_satiri("D"))
            print("kaynak yatay akslar:", kaynak_aks_satiri("Y"))
            print("kaynak açıklık X:", aciklik_x)
            print("kaynak açıklık Y:", aciklik_y)
        else:
            from ortak import grupla, kolon_merkezleri
            merkezler = kolon_merkezleri(pafta.doc, pafta.msp, pafta.kolon_katmanlari)
            xs_c = grupla([m[0] for m in merkezler], pafta.ayar.tol_aks)
            ys_c = grupla([m[1] for m in merkezler], pafta.ayar.tol_aks)
            print(f"aks      : {dx} düşey (1-{dx}) x {dy} yatay (A-{harf(dy - 1) if dy > 0 else 'A'}) | tahmin")
            print("açıklık X:", [round(xs_c[i + 1] - xs_c[i], 1) for i in range(len(xs_c) - 1)])
            print("açıklık Y:", [round(ys_c[i + 1] - ys_c[i], 1) for i in range(len(ys_c) - 1)])
        print(f"boş kesişim: {bos}")
        print(f"çıkış    : {cikis}")
        if rapor.birim_secim_kaynagi:
            print(
                f"birim    : {rapor.birim} | başlık $INSUNITS={rapor.birim_insunits_kodu} "
                f"({rapor.birim_baslik or 'tanınmıyor'}) | kaynak: {rapor.birim_secim_kaynagi} "
                f"| durum: {rapor.birim_durumu}"
            )
            for bulgu in rapor.bulgular:
                if bulgu.kod.startswith("BIRIM_") and bulgu.siddet in ("UYARI", "HATA"):
                    print(f"{bulgu.siddet} {bulgu.kod}: {bulgu.mesaj}")
        if rapor.analiz_bolgesi is not None:
            print(f"analiz bölgesi: {rapor.analiz_bolgesi} | politika: {rapor.bolge_politikasi}")
            print(f"dışlanan nesneler: {rapor.bolge_nesneleri['dislanan_turler']} | nedenler: {rapor.bolge_nesneleri['dislanma_nedenleri']}")
        aks_bulgulari = [b for b in rapor.bulgular if b.kod.startswith("AKS_")]
        for kod, adet in sorted(Counter(b.kod for b in aks_bulgulari).items()):
            bulgu = next(b for b in aks_bulgulari if b.kod == kod)
            print(f"{bulgu.siddet} {kod} ({adet}): {bulgu.mesaj}")
        for bulgu in rapor.bulgular:
            if bulgu.kod.startswith("DWG_"):
                print(f"{bulgu.siddet} {bulgu.kod}: {bulgu.mesaj}")
        if rapor.kaynak_aks_adaylari:
            print(f"sınıflandırılmayan kaynak aks geometrisi: {len(rapor.kaynak_aks_adaylari)} | kaynak aks sayısına dahil değil")

    return rapor


def main():
    parser = argparse.ArgumentParser(description="Structural CAD Analyzer - DXF Aks Üretimi")
    parser.add_argument("giris", nargs="?", default="temiz_kat.dxf", help="Giriş DXF dosyası")
    parser.add_argument("cikis", nargs="?", default="aks_kat.dxf", help="Çıkış DXF dosyası")
    parser.add_argument("--json", action="store_true", help="Çıktıyı JSON formatında ver")
    parser.add_argument("--birim", choices=["mm", "cm", "m"], help="Çizim birimini zorla (mm, cm, m)")
    parser.add_argument("--dwg-okuyucu", choices=["acadsharp"], help="DWG için isteğe bağlı okuyucuyu açıkça seç")

    parser.add_argument("--bolge", nargs=4, type=float, metavar=("XMIN", "YMIN", "XMAX", "YMAX"), help="Dünya koordinatlarında analiz bölgesi")
    args = parser.parse_args()
    try:
        rapor = aks_uret(args.giris, args.cikis, json_cikti=args.json, birim=args.birim, analiz_bolgesi=args.bolge, dwg_okuyucu=args.dwg_okuyucu)
    except (BirimBelirsizHatasi, DwgDonusumHatasi, ValueError) as e:
        sys.exit(f"HATA: {e}")
    if not (rapor.dusey_aks_sayisi or rapor.yatay_aks_sayisi):
        sys.exit("güvenilir kaynak aks veya aks tahmini bulunamadı")


if __name__ == "__main__":
    main()
