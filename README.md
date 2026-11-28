# pafta_araci

AutoCAD ve Sta4CAD öncesi/sonrası yapısal kat planı DXF dosyalarını temizleyen, kiriş ve perde merkez eksenlerini çıkaran, kolon yerleşimine göre aks ızgarası üreten Python aracı.

## Ne Yapar?

- `$INSUNITS` ve çizim geometrisini birlikte değerlendirerek desteklenen (`mm`, `cm`, `m`) birimi seçmeye çalışır; kanıt yetersiz veya çelişkiliyse otomatik analizi durdurur. Kullanıcı tarafından verilen özel ölçek kalibrasyonu ayrı bir varsayımdır; fiziksel doğrulama sayılmaz. Eski R12 (`AC1009`) veya eksik tablolu DXF dosyalarını `AC1015` sürümüne kurtarabilir.
- Farklı ofis standartlarındaki katman adlarını (`KOLON`, `COLUMN`, `z9-COL`, `STUP`, `KIRIS`, `BEAM`, `GREDA`, `PERDE`, `WALL`, `AKS`, `GRID` vb.) eşleştirir.
- Açık kalmış kolon poligonlarını kapatır, üst üste binmiş mükerrer çizgileri eler, `CIRCLE` ve `INSERT` blok kolonlarını okur.
- Paralel çift kiriş çizgilerinden ve kapalı poligon kesitlerden kiriş merkez ekseni (`KIRIS_EKSEN`), perde poligonlarından perde ekseni (`PERDE_EKSEN`) üretir.
- Kolon ağırlık merkezlerini gruplayarak düşey (`1, 2, 3...`) ve yatay (`A, B, C...`) aks çizgileri ile aks balonlarını oluşturur.
- Kiriş ucu/kolon yakınlığı ve aks kesişimleri için geometrik uyarılar ile sınırlı TBDY 2018 ön kontrolleri raporlar; bunlar mesnet doğrulaması, yönetmelik uygunluğu veya taşıyıcı sistem güvenliği kararı değildir. Bulgular istenirse `PAFTA_HATA` katmanında işaretlenebilir.

Kiriş raporunda `kiris_sayisi` geriye dönük olarak tüm adayları içerir.
`guvenilir_kiris_sayisi` geometrik olarak eşleşmiş sınır çiftlerini,
`belirsiz_kiris_sayisi` ise doğrulanmamış tek çizgi ve poligon adaylarını gösterir.
Geometrik eşleşme kirişin yapısal türünün veya kesit yüksekliğinin kanıtı değildir.
Tek çizgi gerçek bir kiriş olabilir; bağımsız kanıt bulunmadan belirsiz kalır.
Kolon/perde şekil sınıfları da fiziksel türün bağımsız mühendislik doğrulaması değildir. Kaynak akslar, kolon merkezlerinden üretilen tahmini koordinatlardan ayrı raporlanır; tahminler kaynak aks olarak sunulmaz.

## Kurulum

```bash
git clone https://github.com/serhanapak/pafta_araci.git
cd pafta_araci
pip install -e ".[dev]"
```

## Kullanım

Komut satırından:

```bash
pafta-temizle ham_pafta.dxf temiz_pafta.dxf
pafta-aks temiz_pafta.dxf aksli_pafta.dxf
```

JSON çıktı almak veya birimi elle sabitlemek için:

```bash
pafta-aks temiz_pafta.dxf aksli_pafta.dxf --birim cm --json
```

İsteğe bağlı ACadSharp DWG okuyucusu açıkça seçilebilir. Dönüşüm geçici
DXF'e yapılır; kaynak DWG değişmez ve analiz çıktısı ayrı bir `.dxf` dosyası
olmalıdır:

```bash
pafta-temizle kaynak.dwg analiz.dxf --dwg-okuyucu acadsharp --birim mm
```

Bu okuyucu varsayılan olarak etkin değildir. Yan süreç ve dağıtım seçenekleri,
MIT lisansları ve kaynak commit bilgisi `pafta/dwg_sidecar/README.md` ile
`pafta/dwg_sidecar/VERSION.md` içinde açıklanır. LibreDWG ile önceden DXF'e
dönüştürülmüş çizimler mevcut DXF akışında açılmaya devam eder; ODA File
Converter ürüne dahil edilmez.

İsteğe bağlı `--bolge XMIN YMIN XMAX YMAX`, çizimin dünya koordinatlarında
bir analiz alanı seçer. Örneğin `pafta-aks giris.dxf sonuc.dxf --birim mm
--bolge 0 0 10000 12000`. Python API'sinde aynı seçim
`KatPaftasi("giris.dxf", birim_zorla="mm", analiz_bolgesi=(0, 0, 10000, 12000))`
ile yapılır. Bölge çizim birimindedir ve kendi başına birim kanıtı değildir.
Yalnızca sınır kutusu bütünüyle bölgeye giren desteklenen nesneler alınır;
sınırı kesen, sınırı hesaplanamayan ve desteklenmeyen nesneler dışlanır.
Rapor, dışlanan nesne türlerini ve nedenlerini içerir. Doğrudan INSERT
yerleşimleri dönüştürülür; iç içe INSERT ve kırpılmış bloklar desteklenmez.
Bölge seçildiğinde çıktı kaynak dosyadan farklı olmalıdır.

Python içinden:

```python
from pafta.kat import KatPaftasi

pafta = KatPaftasi("kat_plani.dxf")
pafta.temizle("temiz.dxf", gorsel_hata=True)
rapor = pafta.aks_uret("aksli.dxf", gorsel_hata=True)

print(rapor.konsol_raporu())
```

## Test

```bash
pytest
```
