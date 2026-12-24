# Devir notu — 2026-12-22 (son güncelleme: 2026-12-23)

Yeni özellikler, katalog güncellemesi, hata düzeltmeleri ve başarım işi tamamlandı.
İş `2851621` commit'iyle `main` ve `experimental` dallarında. Bu commit için GitHub CI iki dalda da
yeşil: `core`, `qt-gui` (569 test geçti, atlanan yok), `native-flm` ve `package-smoke`.
Önceki commit `7dd453b` CI'da kırmızıydı; o hata giderildi.

## Kalan işler

Bu bulut ortamında yapılamayanlar. Gereken: NVIDIA ekran kartlı ve Codeberg'e erişebilen bir bilgisayar.

| Öncelik | İş | Nasıl |
|---|---|---|
| 1 | Yeni komutları RTX makinede deneme | `drstool --driver-check`, `drstool --modernize` (önce `--apply` olmadan), sonra bir oyunla `--run … --with …` |
| 1 | FLM ölçümünü ve taban hızlandırıcıyı NVIDIA sürücüsüyle deneme | `vk-flip-meter-main/build.sh`, sonra `FLM_LOG_LEVEL=INFO`; günlükte `Measurement backend:` satırı `none` olmamalı |
| 2 | Luxtorpeda sürümlerini denetleme | Tool Manager › Luxtorpeda. Codeberg bu bulut ortamının IP adresini engelliyor (429) |

## Karar bekleyen

- **FLM, Vulkan 1.0 uygulamalarında 1.1 işlevi çağırıyor.** Uygulama Vulkan 1.0 isterse
  `query_present_features` (`src/flip_meter.cpp`) yine de `vkGetPhysicalDeviceFeatures2` çağırıyor; doğrulama katmanı
  bunu `UNASSIGNED-API-Version-Violation` olarak bildiriyor. Çağrıyı kaldırmak kurala uygun olur, ama bu
  uygulamalarda `VK_KHR_present_wait` ölçümünü kapatabilir. NVIDIA'da denenmeden değiştirilmedi.
  DXVK ve vkd3d-proton daha yeni bir Vulkan sürümü istediği için etkilenmez.

## 23 Aralık'ta tamamlananlar

- **FLM katmanı gerçek Vulkan yükleyicisiyle çalıştırıldı** (yazılımsal sürücü lavapipe, `vkcube`, 1000×600).
  `FLM_TARGET_FPS=60`, yaklaşık 800 FPS'lik sahneyi 59 FPS'e indirdi; sınırsız kipte ölçülebilir yük yok.
  ASAN temiz. TSAN'ın iki bulgusunun ikisi de lavapipe içinde, FLM kodu geçmiyor. Bu sürücü sunum ölçümünü
  desteklemediği için yalnızca sınırlayıcı denendi.
- **Kırık belge bağlantıları**: `README.md`, depoda ve dal geçmişinde bulunmayan dört dosyaya başvuruyordu
  (`GELISTIRMELER_…` üç dosya ve `BAYESIAN_UPGRADE_TR.md`). Başvurular kaldırıldı.
- **CI eylemleri**: `actions/checkout@v7` ve `actions/setup-python@v7` (Node.js 24).
- **`handoff-regressions.py`** CI'ın `core` işine eklendi; root olmayan kullanıcıyla 0 hata.
- **Lutris sekmesi**: önizleme, onay penceresi, uyarılar ve tarama iletileri Türkçeye çevrildi.

## Bilerek dışarıda bırakılanlar

- **NVAPI başlığı** NVIDIA'da hâlâ R620; daha yeni DRS ayarı yayımlanınca `drs_settings.json` yeniden karşılaştırılmalı.
- **Proton-CachyOS `-llvm` arşivleri** Tool Manager listesine alınmadı; yalnızca standart arşivler sunuluyor.
- Kilitlenme analizi 250 bin satırlık günlükte yaklaşık 1,5 sn sürüyor. Sürenin çoğu imza düzenli
  ifadelerinde; sonucu değiştirme riski olduğundan hızlandırılmadı.

## Katalogların karşılaştırıldığı sürümler

DXVK 3.2.1 · vkd3d-proton 3.2 · dxvk-nvapi 0.9.3 · gamescope 3.17.4 · MangoHud 0.8.5-rc2 · GE-Proton11-19 ·
Proton-CachyOS 11.0-20261204 · Proton-Wineland 11.0-20261222 · dwproton 11.0-20 · dxvk-low-latency 3.2-beta5 · DXVK-Sarek 1.15.0 · d7vk 2.5 ·
NVIDIA 620.85.02, Vulkan beta 621.73.07 · winetricks `cee3f9a`

Son karşılaştırma: 24 Aralık 2026. dwproton ve Luxtorpeda sürüm listelerine bu ortamdan erişilemediği için yeniden bakılmadı.
