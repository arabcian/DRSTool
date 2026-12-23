# Devir notu — 2026-12-22 (son güncelleme: 2026-12-23)

Yeni özellikler, katalog güncellemesi, hata düzeltmeleri ve başarım işi tamamlandı.
İş `2851621` commit'iyle `main` ve `experimental` dallarında. Bu commit için GitHub CI iki dalda da
yeşil: `core`, `qt-gui` (569 test geçti, atlanan yok), `native-flm` ve `package-smoke`.
Önceki commit `7dd453b` CI'da kırmızıydı; o hata giderildi.

## Kalan işler

| Öncelik | İş | Nerede / nasıl |
|---|---|---|
| 1 | RTX makinede deneme | `drstool --driver-check`, `drstool --modernize` (önce `--apply` olmadan), sonra bir oyunla `--run … --with …` |
| 1 | FLM katmanını GPU üzerinde çalıştırma | `vk-flip-meter-main/build.sh`, Vulkan doğrulama katmanı açık bir oyun |
| 2 | Luxtorpeda sürümlerini denetleme | Codeberg'e erişebilen bir ağdan Tool Manager › Luxtorpeda |
| 2 | Kırık belge bağlantıları | `README.md` satır 28, 324, 342 (aşağıda) |
| 3 | CI eylemlerini yükseltme | `.github/workflows/ci.yml`: `actions/checkout@v4`, `actions/setup-python@v5` |
| 3 | `handoff-regressions.py` testini CI'ya ekleme | `core` işi; root olmayan kullanıcı gerekir |
| 3 | Lutris önizlemesindeki İngilizce metinler | `drstool_gui/lutris_sync.py`: `_update_preview`, `_apply_to_game`, `_on_scan_complete` |

Ayrıntılar aşağıda.

## Doğrulanamayanlar

- **Gerçek NVIDIA donanımı ve oyun denenmedi.** Testler ekransız Qt ile çalıştı. Yeni ortam
  değişkenlerinin açıklamaları kaynak koddan ve sürüm notlarından yazıldı, etkileri ölçülmedi.
  Bir RTX makinede `drstool --driver-check` ve "Modernize" düzeltmeleri denenmeli.
- **FLM Vulkan katmanı**: zamanlama testi ve ASAN / UBSAN / TSAN derlemeleri geçti; GPU üzerinde çalıştırılmadı.
- **Luxtorpeda**: 23 Aralık'ta yeniden denendi. Codeberg bu bulut ortamının IP adresini engelliyor (429), yani
  beklemek çözmüyor. Sürüm listesi denetlenemedi; katalog kaydı değişmedi.

## Bilerek dışarıda bırakılanlar

- **NVAPI başlığı** NVIDIA'da hâlâ R620; daha yeni DRS ayarı yayımlanınca `drs_settings.json` yeniden karşılaştırılmalı.
- **Proton-CachyOS `-llvm` arşivleri** Tool Manager listesine alınmadı; yalnızca standart arşivler sunuluyor.

## Fark edilen, dokunulmayan

- `README.md`, `main` ve `experimental` geçmişinde de bulunmayan üç dosyaya başvuruyor: `GELISTIRMELER_F02_F04_F09_TR.md`,
  `GELISTIRMELER_F01_F03_F05_TR.md`, `GELISTIRMELER_F06_F08_F11_TR.md`. Dosyalar eklenmeli ya da başvurular silinmeli.
- CI, `checkout@v4` ve `setup-python@v5` için "Node.js 20 kullanımdan kalktı" uyarısı veriyor. Şimdilik Node.js 24
  ile çalıştırılıyorlar, işler geçiyor.
- Lutris sekmesinin önizlemesindeki ve onay penceresindeki bazı satırlar ("key(s) into system.*" gibi) Türkçe
  arayüzde de İngilizce. Çeviri testi yalnızca `tr("…")` içindeki metinleri denetlediği için bunları yakalamıyor.
- `lutris-game-tune-main/tests/handoff-regressions.py` CI'da ve `run-tests.sh` içinde çağrılmıyor.
  Root olmayan kullanıcıyla elle çalıştırıldı: 0 hata.
- Kilitlenme analizi 250 bin satırlık günlükte yaklaşık 1,5 sn sürüyor. Sürenin çoğu imza düzenli
  ifadelerinde; sonucu değiştirme riski olduğundan elle hızlandırılmadı.

## Katalogların karşılaştırıldığı sürümler

DXVK 3.2.1 · vkd3d-proton 3.2 · dxvk-nvapi 0.9.3 · gamescope 3.17.3 · MangoHud 0.8.5-rc2 · GE-Proton11-19 ·
Proton-CachyOS 11.0-20261204 · dwproton 11.0-20 · dxvk-low-latency 3.2-beta5 · DXVK-Sarek 1.15.0 · d7vk 2.5 ·
NVIDIA 620.85.02 · winetricks `cee3f9a`
