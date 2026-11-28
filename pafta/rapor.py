import json
from dataclasses import dataclass, field

from pafta.hata import Bulgu, _json_deger, kategori_ozeti, ozet


@dataclass
class AnalizRaporu:
    # Eski çağıranlar için alan adlarını, sırasını ve varsayılanları koru.
    dosya_adi: str = ""
    cikis_dosyasi: str = ""
    birim: str = "cm"
    birim_baslik: str | None = None
    birim_medyan: float | None = None
    katmanlar: dict = field(default_factory=dict)

    # Eleman sayıları
    kolon_sayisi: int = 0
    poly_kolon_sayisi: int = 0
    blok_kolon_sayisi: int = 0
    kiris_sayisi: int = 0
    cift_cizgi_eksen_sayisi: int = 0
    tek_cizgi_sayisi: int = 0
    perde_sayisi: int = 0
    perde_eksen_sayisi: int = 0

    # Aks bilgileri
    dusey_aks_sayisi: int = 0
    yatay_aks_sayisi: int = 0
    aciklik_x: list[float] = field(default_factory=list)
    aciklik_y: list[float] = field(default_factory=list)
    bos_aks_kesisimi: int = 0

    # Düzeltme ve temizleme istatistikleri
    acik_kolon_kapatilan: int = 0
    cakisik_kolon_silinen: int = 0
    gecersiz_kolon_silinen: int = 0
    cakisik_blok_sayisi: int = 0
    sifir_olcek_blok_sayisi: int = 0
    uc_yakalanan_kiris: int = 0
    cakisik_kiris_silinen: int = 0
    sifir_boy_kiris_silinen: int = 0
    kolon_disi_uc_sayisi: int = 0

    # Bulgular ve yeni rapor API'sinin ek alanları
    bulgular: list[Bulgu] = field(default_factory=list)
    kolon_sonuc: object | None = None
    kiris_sonuc: object | None = None
    perde_sonuc: object | None = None
    analiz_bolgesi: tuple | None = None
    bolge_politikasi: str | None = None
    bolge_nesneleri: dict | None = None
    guvenilir_kiris_sayisi: int = 0
    belirsiz_kiris_sayisi: int = 0
    kiris_adaylari: list = field(default_factory=list)
    kiris_sayisi_anlami: str = "geometrik ve belirsiz aday toplamı"
    dikey_elemanlar: list = field(default_factory=list)
    dikey_sinif_sayilari: dict = field(default_factory=dict)
    # None means the vertical-element analysis was not run (e.g. aks-only API).
    tekil_dikey_geometri_adedi: int | None = None
    kolon_perde_sayilari_anlami: str = 'Eski sayılar geometrik aday toplamlarıdır; yapı türü kesin değildir'
    kiris_kanit_ozeti: dict = field(default_factory=dict)
    birim_insunits_kodu: int | None = None
    birim_secim_kaynagi: str | None = None
    birim_durumu: str | None = None
    birim_guven_aciklamasi: str | None = None
    birim_olcum_adedi: int | None = None
    birim_fiziksel_gozlem_adedi: int | None = None
    birim_bagimsiz_kaynak_adedi: int | None = None
    birim_geometrik_adayi: str | None = None
    # Additive shared-layer shape findings; not included in physical/legacy
    # column or wall counters. Kept last to preserve positional construction.
    geometrik_perde_adaylari: list = field(default_factory=list)
    # Unclassified source-line geometry; never included in source axis counts.
    kaynak_aks_adaylari: list = field(default_factory=list)
    # Column-center estimates are explicit and separate from source geometry.
    tahmini_akslar: list = field(default_factory=list)
    # Optional DWG reader provenance; absent for direct DXF analysis.
    dwg_okuyucu_ozeti: dict | None = None
    # Additive scale provenance. Legacy ``birim`` remains the selected
    # physical target unit; coordinates and geometry lengths remain raw WCS.
    geometrik_olcu_birimi: str = "HAM_CAD_BIRIMI"
    olcek_ham_birim_per_birim: float | None = None
    olcek_kaynagi: str | None = None
    kalibrasyon_durumu: str | None = None
    kalibrasyon_referans_adedi: int = 0
    kalibrasyon_bagimsiz_referans_adedi: int = 0
    kalibrasyon_tekrar_adedi: int = 0
    kalibrasyon_katsayilari: list = field(default_factory=list)
    kalibrasyon_tutarlilik_toleransi: float | None = None
    kalibrasyon_tolerans_gerekcesi: str | None = None
    kalibrasyon_referanslari: list = field(default_factory=list)
    # Additive source-topology findings; kept last to preserve positional API.
    kiris_sembolleri: list = field(default_factory=list)

    def bulgu_ozeti(self) -> dict:
        """Return the legacy severity counts (BILGI/UYARI/HATA)."""
        return ozet(self.bulgular)

    def kategori_ozeti(self) -> dict:
        return kategori_ozeti(self.bulgular)

    def to_dict(self) -> dict:
        # Include dataclass fields and attributes dynamically added by KatPaftasi.
        sonuc = {ad: _json_deger(deger) for ad, deger in vars(self).items()}
        sonuc["bulgu_ozeti"] = self.bulgu_ozeti()
        sonuc["kategori_ozeti"] = self.kategori_ozeti()
        return sonuc

    def to_json(self, indent: int = 2) -> str:
        return json.dumps(self.to_dict(), ensure_ascii=False, indent=indent, allow_nan=False)

    def konsol_raporu(self) -> str:
        lines = [
            f"giriş : {self.dosya_adi}",
            f"KOLON : {self.kolon_sayisi} adet aday ({self.poly_kolon_sayisi} polyline + {self.blok_kolon_sayisi} blok) | "
            f"açık->kapalı {self.acik_kolon_kapatilan} | çakışık silinen {self.cakisik_kolon_silinen} | "
            f"geçersiz silinen {self.gecersiz_kolon_silinen} | çakışık blok (silinmedi) {self.cakisik_blok_sayisi}",
            f"KİRİŞ : {self.kiris_sayisi} adet aday | çift çizgiden eksen {self.cift_cizgi_eksen_sayisi} | "
            f"tek çizgi {self.tek_cizgi_sayisi} | uç yakalanan {self.uc_yakalanan_kiris} | "
            f"çakışık silinen {self.cakisik_kiris_silinen} | sıfır boy silinen {self.sifir_boy_kiris_silinen} | "
            f"kolon dışı uç {self.kolon_disi_uc_sayisi}",
            *(
                [f"PERDE : {self.perde_sayisi} adet aday | eksen {self.perde_eksen_sayisi}"]
                if self.perde_sayisi else []
            ),
            f"çıkış : {self.cikis_dosyasi}",
        ]
        if self.geometrik_perde_adaylari:
            lines.append(
                f"ortak katman bileşik kesit inceleme adayları: {len(self.geometrik_perde_adaylari)} "
                "(geometrik şekil kaydı; fiziksel perde türü doğrulanmadı)"
            )
        if self.tahmini_akslar:
            lines.append(
                f"aks tahmini : {len(self.tahmini_akslar)} adet kolon merkezinden türetildi; "
                "kaynak aks değildir ve doğrulanmamıştır"
            )
        if self.kaynak_aks_adaylari:
            lines.append(
                f"kaynak aks geometrisi inceleme adayı: {len(self.kaynak_aks_adaylari)}; "
                "aks sayısına dahil değildir"
            )
        if self.analiz_bolgesi is not None:
            lines.append(f"analiz bölgesi : {self.analiz_bolgesi} | politika: {self.bolge_politikasi}")
            lines.append(f"dışlanan nesneler : {self.bolge_nesneleri['dislanan_turler']} | nedenler: {self.bolge_nesneleri['dislanma_nedenleri']}")
        if self.birim_secim_kaynagi:
            lines.append(
                f"birim : {self.birim} | başlık $INSUNITS={self.birim_insunits_kodu} "
                f"({self.birim_baslik or 'tanınmıyor'}) "
                f"| karar kaynağı: {self.birim_secim_kaynagi} | durum: {self.birim_durumu}"
            )
        lines.append("geometri ve WCS koordinatları: ham CAD birimi")
        if self.kalibrasyon_durumu:
            lines.append(
                f"özel ölçek: 1 {self.birim} = {self.olcek_ham_birim_per_birim:.12g} ham CAD birimi "
                f"| durum: {self.kalibrasyon_durumu} | referans: {self.kalibrasyon_referans_adedi} "
                f"(farklı WCS aralığı: {self.kalibrasyon_bagimsiz_referans_adedi}; "
                "kaynakların bağımsızlığı doğrulanmadı)"
            )
        lines.append(f"kiriş adayları : {self.guvenilir_kiris_sayisi} geometrik eşleşme | {self.belirsiz_kiris_sayisi} belirsiz")
        kanit = self.kiris_kanit_ozeti
        if not kanit and self.kiris_adaylari:
            adaylar = self.kiris_adaylari
            kanit = {
                "geometrik_cift_adedi": sum(a.get("kanitlar", {}).get("geometri", {}).get("durum") == "GEOMETRIK_CIFT" for a in adaylar),
                "kaynakta_eslesen_etiket_adedi": sum(a.get("kanitlar", {}).get("kaynak_etiket", {}).get("durum") == "KAYNAKTA_ESLESTI" for a in adaylar),
                "etiket_belirsiz_adedi": sum(a.get("kanitlar", {}).get("kaynak_etiket", {}).get("durum") != "KAYNAKTA_ESLESTI" for a in adaylar),
                "uc_destegi_belirsiz_adedi": sum(a.get("kanitlar", {}).get("uc_destegi", {}).get("durum") == "BELIRSIZ" for a in adaylar),
                "fiziksel_kiris_dogrulanan_adedi": 0,
            }
        if kanit:
            lines.append(
                "kiriş kanıtları: "
                f"geometrik çift={kanit.get('geometrik_cift_adedi', 0)} | "
                f"kaynak KZ eşleşmesi={kanit.get('kaynakta_eslesen_etiket_adedi', 0)} | "
                f"etiket belirsiz={kanit.get('etiket_belirsiz_adedi', 0)} | "
                f"uç desteği belirsiz={kanit.get('uc_destegi_belirsiz_adedi', 0)} | "
                f"fiziksel kiriş doğrulandı={kanit.get('fiziksel_kiris_dogrulanan_adedi', 0)}"
            )
            lines.append("not: kiris_sayisi ve guvenilir_kiris_sayisi fiziksel kiriş adedi değildir.")
        lines.append(
            f"motor aday sayaçları: kolon={self.kolon_sayisi} | perde={self.perde_sayisi} "
            "(bağımsız motor sonuçları; tekil eleman sayısı değildir)"
        )
        if self.tekil_dikey_geometri_adedi is not None:
            lines.append(
                f"tekil dikey geometri: {self.tekil_dikey_geometri_adedi} aday "
                "(kesin yapı elemanı adedi değildir)"
            )
        if self.dikey_sinif_sayilari:
            lines.append(f"düşey eleman adayları : {self.dikey_sinif_sayilari} (kesin yapı türü değildir)")
        if (
            self.birim_baslik
            and self.birim_baslik != self.birim
            and not any(b.kod == "BIRIM_SECIM_BASLIK_CELISKISI" for b in self.bulgular)
        ):
            lines.append(f"UYARI: seçilen birim {self.birim}, DXF başlığı {self.birim_baslik}; birim doğrulanmadı")

        # JSON'daki bulguları standart metin raporunda da göster. Aynı kod ve
        # mesajla tekrarlanan bulguları adet ve örnek handle'larla grupla.
        bulgu_gruplari = {}
        for bulgu in self.bulgular:
            if bulgu.siddet not in ("UYARI", "HATA"):
                continue
            mesaj = bulgu.mesaj or "Açıklama yok"
            anahtar = (bulgu.siddet, bulgu.kod, mesaj)
            grup = bulgu_gruplari.setdefault(anahtar, {"adet": 0, "handlelar": []})
            grup["adet"] += 1
            if bulgu.handle and bulgu.handle not in grup["handlelar"]:
                grup["handlelar"].append(bulgu.handle)

        if bulgu_gruplari:
            lines.append("UYARILAR VE DIŞLAMALAR:")
            for (siddet, kod, mesaj), grup in bulgu_gruplari.items():
                satir = f"- {siddet} {kod} ({grup['adet']}): {mesaj}"
                handlelar = grup["handlelar"]
                if handlelar:
                    ornekler = ", ".join(handlelar[:4])
                    kalan = len(handlelar) - 4
                    if kalan > 0:
                        ornekler += f", +{kalan}"
                    satir += f" [handle: {ornekler}]"
                lines.append(satir)
        return "\n".join(lines)
