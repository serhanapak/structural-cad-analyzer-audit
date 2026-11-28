import sys
import argparse
from pathlib import Path

from pafta.kat import KatPaftasi
from pafta.rapor import AnalizRaporu


def temizle(
    giris: str = "bozuk_kat.dxf",
    cikis: str = "temiz_kat.dxf",
    json_cikti: bool = False,
    katman_secimleri: dict | None = None,
    birim: str | None = None,
    analiz_bolgesi=None,
    dwg_okuyucu: str | None = None,
) -> AnalizRaporu:
    """
    DXF dosyasındaki kolon ve kiriş katmanlarını inceler, açık kolonları kapatır,
    çakışık elemanları birim duyarlı yöntemle ayıklar, kiriş eksenlerini türetir
    ve güvenli biçimde kaydeder.
    """
    pafta = KatPaftasi(giris, secimler=katman_secimleri, birim_zorla=birim, analiz_bolgesi=analiz_bolgesi, dwg_okuyucu=dwg_okuyucu)
    rapor = pafta.temizle(cikis)

    if json_cikti:
        print(rapor.to_json())
    else:
        print(rapor.konsol_raporu())

    return rapor


def main():
    parser = argparse.ArgumentParser(description="Structural CAD Analyzer - DXF Temizleme ve Eksen Çıkarma")
    parser.add_argument("giris", nargs="?", default="bozuk_kat.dxf", help="Giriş DXF dosyası")
    parser.add_argument("cikis", nargs="?", default="temiz_kat.dxf", help="Çıkış DXF dosyası")
    parser.add_argument("--json", action="store_true", help="Çıktıyı JSON formatında ver")
    parser.add_argument("--birim", choices=["mm", "cm", "m"], help="Çizim birimini zorla (mm, cm, m)")
    parser.add_argument("--dwg-okuyucu", choices=["acadsharp"], help="DWG için isteğe bağlı okuyucuyu açıkça seç")

    parser.add_argument("--bolge", nargs=4, type=float, metavar=("XMIN", "YMIN", "XMAX", "YMAX"), help="Dünya koordinatlarında analiz bölgesi")
    args = parser.parse_args()
    try:
        temizle(args.giris, args.cikis, json_cikti=args.json, birim=args.birim, analiz_bolgesi=args.bolge, dwg_okuyucu=args.dwg_okuyucu)
    except Exception as e:
        sys.exit(f"HATA: {e}")


if __name__ == "__main__":
    main()
