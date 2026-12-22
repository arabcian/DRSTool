# Devir notu — 2026-12-22

Yeni özellikler, katalog güncellemesi, hata düzeltmeleri ve başarım işi tamamlandı.
Aşağıdakiler bu ortamda bitirilemedi ya da bilerek yapılmadı.

## Doğrulanamayanlar

- **Gerçek NVIDIA donanımı ve oyun denenmedi.** Testler ekransız Qt ile çalıştı. Yeni ortam
  değişkenlerinin açıklamaları kaynak koddan ve sürüm notlarından yazıldı, etkileri ölçülmedi.
  Bir RTX makinede `drstool --driver-check` ve "Modernize" düzeltmeleri denenmeli.
- **FLM Vulkan katmanı**: zamanlama testi ve ASAN / UBSAN / TSAN derlemeleri geçti; GPU üzerinde çalıştırılmadı.
- **Luxtorpeda**: Codeberg 429 (istek sınırı) döndürdüğü için sürüm listesi denetlenemedi; katalog kaydı değişmedi.

## Bilerek dışarıda bırakılanlar

- **NVAPI başlığı** NVIDIA'da hâlâ R620; daha yeni DRS ayarı yayımlanınca `drs_settings.json` yeniden karşılaştırılmalı.
- **Proton-CachyOS `-llvm` arşivleri** Tool Manager listesine alınmadı; yalnızca standart arşivler sunuluyor.

## Fark edilen, dokunulmayan

- `README.md`, depoda bulunmayan `GELISTIRMELER_F02_F04_F09_TR.md` dosyasına başvuruyor.
- `lutris-game-tune-main/tests/handoff-regressions.py` CI'da ve `run-tests.sh` içinde çağrılmıyor.
  Root olmayan kullanıcıyla elle çalıştırıldı: 0 hata.
- Kilitlenme analizi 250 bin satırlık günlükte yaklaşık 1,5 sn sürüyor. Sürenin çoğu imza düzenli
  ifadelerinde; sonucu değiştirme riski olduğundan elle hızlandırılmadı.

## Katalogların karşılaştırıldığı sürümler

DXVK 3.2.1 · vkd3d-proton 3.2 · dxvk-nvapi 0.9.3 · gamescope 3.17.3 · MangoHud 0.8.5-rc2 · GE-Proton11-19 ·
Proton-CachyOS 11.0-20261204 · dwproton 11.0-20 · dxvk-low-latency 3.2-beta5 · DXVK-Sarek 1.15.0 · d7vk 2.5 ·
NVIDIA 620.85.02 · winetricks `cee3f9a`
