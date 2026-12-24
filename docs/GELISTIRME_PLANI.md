# DRSTool geliştirme planı

Tarih: 24 Aralık 2026 · Temel alınan sürüm: `experimental` dalı, `a9b70de`

Bu plan, 30 maddelik fikir listesinden seçilen 21 maddeyi kapsar. Madde numaraları fikir listesindeki numaralardır.
İş altı aşamaya bölündü. Önce veri biçimi, testler ve sürüm yayını sağlamlaştırılır, sonra kullanıcıya görünen
özellikler gelir. Her aşama kendi başına yayımlanabilir.

- [Geliştirme tablosu](#geliştirme-tablosu)
- [Bağımlılıklar](#bağımlılıklar)
- [Her iş için ortak kurallar](#her-iş-için-ortak-kurallar)
- Aşamalar: [0](#aşama-0-zemin) · [1](#aşama-1-başlatma-ve-doğrulama) · [2](#aşama-2-ölçüm-ve-donanım) ·
  [3](#aşama-3-genel-bakış-ve-bakım) · [4](#aşama-4-içerik-ve-ekosistem) · [5](#aşama-5-dağıtım)
- [Karar bekleyenler](#karar-bekleyenler)
- [Gerçek donanımda denenecekler](#gerçek-donanımda-denenecekler)
- [Kapsam dışı](#kapsam-dışı)

## Geliştirme tablosu

Efor: **S** tek modül, **M** birkaç modül ve arayüz, **L** yeni alt sistem. "PR", işin kaç ayrı değişiklik isteğine
bölüneceğidir.

| Sıra | No | İş | Aşama | Efor | PR | Önce bitmesi gereken | Durum |
|---|---|---|---|---|---|---|---|
| 1 | 29 | Rastgele girdiyle ayrıştırıcı testleri | 0 | S | 1 | yok | Bitti |
| 2 | 20 | Profil dosyasına şema sürümü | 0 | S | 1 | 29 | Bitti |
| 3 | 24 | Sürüm yayın hattı | 0 | S | 1 | yok | Bitti (ilk etiket onayını bekliyor) |
| 4 | 30a | Canlı süreç mantığını çekirdeğe taşıma | 1 | S | 1 | yok | Bitti |
| 5 | 1 | Profili kendisi bulan başlatma | 1 | S | 1 | yok | Bitti (donanımda denenmedi) |
| 6 | 7 | Başlatma sonrası otomatik doğrulama | 1 | M | 1 | 30a, 1 | Bitti (gerçek donanımda denenmedi) |
| 7 | 2 | Güvenli başlatma | 1 | M | 1 | 1 | Bitti (gerçek donanımda denenmedi) |
| 8 | 4 | Ayarın yanında etki rozeti | 1 | S | 1 | yok | Bitti |
| 9 | 27 | FLM'i CI'da gerçek Vulkan yükleyicisiyle çalıştırma | 2 | M | 1 | yok | Tamamlandı (CI'da 20 temiz koşuya kadar engellemez) |
| 10 | 9 | Darboğaz teşhisi | 2 | M | 1 | yok | Kod tamam, gerçek GPU kayıtları bekliyor |
| 11 | 11 | Oturumda GPU telemetrisi | 2 | M | 1 | 9 | Kod tamam, RTX makinede A/B denemesi bekliyor |
| 12 | 30b | Oyun kartını parçalara ayırma | 2 | M | 1 | yok | Tamamlandı |
| 13 | 12 | Ekranı otomatik tanıma | 2 | M | 2 | 30b | Kod tamam, RTX makinede EDID denemesi bekliyor |
| 14 | 18 | Güncelleme bildirimi | 3 | S | 1 | 24 | Tamamlandı |
| 15 | 30c | Ana pencere kurulumunu bölme | 3 | M | 1 | yok | Tamamlandı |
| 16 | 5 | "Ne değişti?" paneli | 3 | M | 2 | 18, 30c | Tamamlandı |
| 17 | 30d | Lutris yazma mantığını çekirdeğe taşıma | 3 | M | 1 | 29 | Tamamlandı |
| 18 | 6 | Toplu Proton taşıma | 3 | M | 2 | 30d | Tamamlandı |
| 19 | 22 | Tam yedek ve makine taşıma | 3 | M | 2 | 20 | Tamamlandı |
| 20 | 16 | Tarifleri düzenleme ve paylaşma | 4 | M | 2 | 20 | Tamamlandı |
| 21 | 17 | Uygulamadan bağımsız katalog güncellemesi | 4 | M | 2 | 16, 24 | Kod ve anahtar tamam, ilk imzalı paket sürümle çıkacak |
| 22 | 15 | OptiScaler yöneticisi | 4 | L | 2 | 29 | Yol A ve Yol B tamam, oyunda deneme bekliyor |
| 23 | 19 | Topluluk profil deposu | 4 | L | 3 | 16, 17 | Ertelendi: depo şimdilik açılmayacak (24 Aralık kararı) |
| 24 | 25 | AppImage | 5 | M | 1 | 24 | Kod tamam, gerçek masaüstünde deneme bekliyor |

30 numara tek seferde yapılmaz. Dört parçaya bölündü ve her parça, ihtiyaç duyan özellikten hemen önceye konuldu.

## Bağımlılıklar

```mermaid
flowchart LR
  29[29 Ayrıştırıcı testleri] --> 20[20 Şema sürümü]
  29 --> 30d[30d Lutris çekirdeği]
  29 --> 15[15 OptiScaler]
  20 --> 22[22 Tam yedek]
  20 --> 16[16 Tarifler]
  24[24 Sürüm hattı] --> 18[18 Güncelleme bildirimi]
  24 --> 17[17 Katalog güncellemesi]
  24 --> 25[25 AppImage]
  30a[30a Canlı süreç çekirdeği] --> 7[7 Otomatik doğrulama]
  1[1 Kendisi bulan başlatma] --> 7
  1 --> 2[2 Güvenli başlatma]
  9[9 Darboğaz teşhisi] --> 11[11 GPU telemetrisi]
  30b[30b Oyun kartı] --> 12[12 Ekran tanıma]
  18 --> 5[5 Ne değişti paneli]
  30c[30c Ana pencere] --> 5
  30d --> 6[6 Toplu Proton taşıma]
  16 --> 17
  16 --> 19[19 Topluluk deposu]
  17 --> 19
```

4 ve 27 numaraların bağımlılığı yoktur, araya alınabilir.

## Her iş için ortak kurallar

Bir iş ancak şunlar tamamsa bitmiş sayılır:

1. **Mantık `drstool_core` içindedir.** Yeni hesaplama ve dosya işlemleri Qt'siz yazılır, arayüz yalnızca gösterir.
2. **Önce önizleme, sonra yazma.** Kullanıcının dosyasını değiştiren her iş farkı gösterir, yedek alır ve
   `file_transactions` üzerinden yazar.
3. **Bilinmeyen, sorun sayılmaz.** Okunamayan bilgi "bilinmiyor" olarak gösterilir, uyarı üretmez.
4. **Ağ yalnızca kullanıcı isterse kullanılır.** Yeni bir ağ erişimi README'deki "Network access" bölümüne yazılır.
5. **Testler.** Çekirdek testleri `scripts/verify-core.sh` listesine elle eklenir, çünkü o betik dosyaları tek tek
   sayar. Arayüz testleri `tests/` altında `QT_QPA_PLATFORM=offscreen` ile çalışır.
6. **Türkçe metin.** Her yeni `tr(...)` metni `translations_tr.json` dosyasına girer. `test_translations.py` eksikleri
   yakalar.
7. **Belge.** `README.md` ve `README.tr.md` aynı PR'da güncellenir.
8. **Paketler.** Yeni veri dosyaları `pyproject.toml` içindeki paket verisine uymalıdır. Yeni bağımlılık eklenirse
   ebuild, PKGBUILD ve `install.sh` da değişir. Planda çalışma zamanına yeni bağımlılık yoktur.

---

## Aşama 0: Zemin

Kullanıcıya görünen değişiklik azdır. Sonraki aşamalarda veri kaybı riskini düşürür.

### 29. Rastgele girdiyle ayrıştırıcı testleri

**Amaç:** Kullanıcının oyun ayarını tutan dosyaları okuyup yazan kodun, beklenmedik girdide veri kaybetmediğini
kanıtlamak.

**Bugün:** 650'den fazla test var, ayrıştırıcı testleri elle seçilmiş örneklere dayanıyor.

**Yapılacaklar**
- Hypothesis'i yalnızca test bağımlılığı olarak CI'a ekle.
- `tests/test_properties_core.py` (Qt'siz) ve `tests/test_properties_gui.py` dosyalarını oluştur.
- Kurallar:
  - `steam_shortcuts`: oku, yaz, bayt bayt aynı kalsın.
  - `steam_utils` VDF düzenleme: bir oyunun değeri değişince diğer oyunların metni değişmesin.
  - `yaml_merge`: DRSTool'un yönetmediği anahtarlar ve yorumlar korunsun.
  - `share_code`: kodla, çöz, aynı profil çıksın. Bozuk kod yalnızca `ShareCodeError` versin.
  - `launch_import` ve `launch_line`: üretilen satır geri okununca aynı ayarlar çıksın.
  - `state.layer_diff` ve `resolve_layers`: katmana bölünen profil birleştirilince aynı çıksın.
  - `nip_import`: bozuk dosya anlaşılır hata versin, çökmesin.
- CI için sabit tohum ve sınırlı örnek sayısı, elle çalıştırma için daha geniş bir profil tanımla.

**Kabul ölçütleri**
- CI'ın toplam süresi en çok 30 saniye uzar.
- Bulunan her hata, küçültülmüş örneğiyle kalıcı bir testtir.

**Risk:** Testler var olan hataları ortaya çıkarabilir. Düzeltmeler ayrı commit olur, kural gevşetilmez.

### 20. Profil dosyasına şema sürümü

**Amaç:** `profiles.json` biçimi ileride değiştiğinde eski ve yeni DRSTool'un dosyayı bozmamasını sağlamak.

**Bugün:** Dosya düz bir `{profil adı: profil}` sözlüğü. Sürüm bilgisi yok. `game_links.json` ve `recipes.json`
dosyalarında `version` alanı var.

**Tasarım:** Dosyayı bir zarfa sarmak yerine ayrılmış tek bir anahtar eklenir: `"$drstool": {"schema": 2}`. Eski
sürümler bunu bozuk bir profil gibi listeler ama diğer profilleri okumaya devam eder ve anahtarı kaydederken korur.
Zarf kullanılsaydı eski sürüm hiçbir profili göremezdi.

**Yapılacaklar**
- `drstool_core/profile_store.py`: ayrıştırma, yazma ve sıralı geçiş adımları (`1 → 2`).
- `SettingsManager._load_profiles`, `_save_profiles` ve `reload_from_disk` bu modülü kullansın.
- Geçmiş anlık görüntülerini okuyan `history.py` ve `profile_io.parse_profile_import` ayrılmış anahtarı profil sanmasın.
- İlk geçişte eski dosyanın kopyası `profiles.v1.json` olarak kalsın.
- Dosya bilinenden yeni bir şema taşıyorsa salt okunur açılsın, üzerine yazılmasın ve nedeni söylensin.
- `tests/data/profiles/` altında her şema için örnek dosya sakla.

**Kabul ölçütleri**
- Sürümsüz, sürümlü, bozuk ve gelecekten gelen dosyanın dördü de testle kapsanır.
- Geçiş iki kez çalışınca ikinci çalışma dosyayı değiştirmez.
- `a9b70de` sürümü yeni dosyayı açtığında gerçek profiller görünür ve kullanılabilir.

### 24. Sürüm yayın hattı

**Amaç:** Kullanıcının hangi sürümde olduğunu bilmesi ve etiketli, doğrulanabilir paket indirebilmesi.

**Bugün:** GitHub'da etiket ve sürüm yok. `pyproject.toml` 24 Kasım'dan beri `2026.11.19.3` diyor. Komut satırında
`--version` seçeneği yok. `main`, `experimental` dalının 20 commit gerisinde.

**Yapılacaklar**
- Var olan tarih biçimli sürüm numarasını koru: `YYYY.M.D[.N]`. Tek kaynak `drstool_core/version.py`
  olsun, `pyproject.toml` oradan okusun. (İlk planda tek kaynak `pyproject.toml` idi. ebuild ve `install.sh`
  kurulumunda o dosya bulunmadığı için değişti.)
- `drstool --version` ve arayüzde sürüm satırı ekle. Git kopyasından çalışırken commit de görünsün.
- `CHANGELOG.md` aç, ilk kayıt son büyük değişiklikleri özetlesin.
- `.github/workflows/release.yml`: `v*` etiketi gelince CI'ı çalıştır, etiketin `pyproject.toml` ile aynı olduğunu
  denetle, wheel ve kaynak paketini kur, `SHA256SUMS` üret, GitHub sürümünü değişiklik listesiyle yayımla.
- Wheel'i temiz bir ortama kurup `drstool --version` ve `drstool --list-profiles` çalıştıran bir adım ekle.
- Paketçiler için etikete dayanan PKGBUILD ve ebuild örneği ikinci adımda gelsin, canlı paketler kalsın.

**Kabul ölçütleri**
- Etiket ile paket sürümü farklıysa yayın durur.
- Yayımlanan wheel temiz ortamda açılır.

**Kullanıcı adımı:** İlk sürüm etiketini ve `experimental` dalının `main` dalına ne zaman birleşeceğini sen
onaylarsın.

---

## Aşama 1: Başlatma ve doğrulama

Sonunda kullanıcı tek bir satırla oyunu başlatır ve ayarın ulaşıp ulaşmadığını sormadan öğrenir.

### 30a. Canlı süreç mantığını çekirdeğe taşıma

`live_process.py` içindeki süreç bulma, ortam ve modül okuma ile DRS geri okuma işlevleri
`drstool_core/live_process.py` dosyasına taşınır. Sayfanın davranışı değişmez. Kabul ölçütü, var olan testlerin
değişmeden geçmesi ve yeni modülün Qt olmadan içe aktarılmasıdır.

### 1. Profili kendisi bulan başlatma

**Amaç:** Her oyuna aynı satırı yazmak ve profil adı değişince başlatmanın bozulmamasını sağlamak.

**Bugün:** `--run PROFİL` adı elle ister. Ad bulunamazsa oyun başlamaz ve çıkış kodu 2 olur. Profil ile oyun bağı
`game_links.json` içinde zaten tutuluyor ve yeniden adlandırmayı izliyor.

**Tasarım**
- Yazım: `drstool --run @game -- %command%`. `@game`, `auto` adlı bir profille karışmaması için seçildi. Bu adda bir
  profil varsa o profil kazanır.
- Oyun şu sırayla bulunur:
  1. Açık verilen `--game-key`.
  2. Steam'in `SteamAppId` değeri.
  3. Heroic'in `HEROIC_APP_NAME` değeri.
- Lutris'in verdiği ortamda oyunun yapılandırma kimliği bulunamadı (`GAME_NAME` var, kimlik yok). Bu yüzden Lutris
  sekmesi satıra `--game-key lutris:<kimlik>` yazar. Steam'e eklenen Steam dışı kısayollar da aynı yolu kullanır.
- Bağlı profil yoksa veya silinmişse oyun ayarsız başlar ve bildirim gösterilir. `--strict` verilirse başlamaz.

**Yapılacaklar**
- `drstool_core/run_target.py`: oyun anahtarını ve profili bulan saf işlev.
- `cli_exec` ve `_record_cli` bu işlevi kullansın. `--with` ve `--env` aynı biçimde çalışsın.
- `game_links` hedefine `mode: "live"` ekle. `link_status` bu oyunlar için "canlı" desin, "geride" demesin.
- Eşitleme sekmelerine "Canlı satır yaz" seçeneği ekle. Seçilince DRSTool'un daha önce yazdığı değişkenler aynı
  yazmada temizlensin, ayarlar iki kez uygulanmasın.
- Oyunun ortamına `DRSTOOL_GAME_KEY` koy, 7 numara süreci bununla bulur.

**Dosyalar:** `cli.py`, `game_links.py`, `game_card.py`, `launchers.py`, `lutris_sync.py`, `steam_shortcuts_ui.py`.

**Kabul ölçütleri**
- Profil yeniden adlandırıldıktan sonra aynı satır çalışır.
- Bağsız oyun, açık uyarıyla başlar.
- Var olan `--run PROFİL` davranışı ve çıkış kodları değişmez.

**Risk:** Kullanıcı Steam'i Flatpak olarak kullanıyorsa `drstool` komutu kapsayıcının içinde görünmeyebilir. Sekme bu
durumda canlı satırı önermemeli.

### 7. Başlatma sonrası otomatik doğrulama

**Amaç:** Oynat'a bastıktan sonra "ayarlar ulaştı" ya da "şu 3 ayar ulaşmadı" bilgisini kendiliğinden vermek.

**Bugün:** Canlı süreç sayfası bu karşılaştırmayı yapıyor. Süreci kullanıcı seçiyor ve beklenen değerler editörden
alınıyor.

**Yapılacaklar**
- `drstool_core/launch_check.py`: beklenen değerleri editörden değil, oyuna yazılan profilden al.
- Süreci sırayla `DRSTOOL_GAME_KEY`, `SteamAppId`, `HEROIC_APP_NAME`, Wine prefix'i ve oyun klasörüyle eşleştir.
  Birden çok aday varsa en çok bellek kullananı seç ve kararlı olmasını bekle.
- Oynat'tan sonra arka planda en çok 3 dakika ara. Süreç bulununca ortamı hemen, yüklenen DLL'leri ise kısa bir
  beklemeden sonra oku.
- Sonuç tek bildirim olsun. Sorun varsa bildirimdeki düğme, Canlı süreç sayfasını o süreç seçili olarak açsın.
- Son sonucu oyun kartında göster.
- Görünüm ayarlarına kapatma seçeneği ekle.

**Kabul ölçütleri**
- Süreç bulunamazsa "doğrulanamadı" denir, "ayar ulaşmadı" denmez.
- Sahte `/proc` ağacıyla şu dört durum testlidir: eşleşen, değiştirilmiş, eksik ve bulunamayan süreç.
- Arama sırasında arayüz donmaz.

**Risk:** Anti-cheat bulunan oyunda otomatik okuma varsayılan olarak kapalı olmalı. Elle kullanılan sayfa değişmez.

### 2. Güvenli başlatma

**Amaç:** Bir ayar oyunu açılışta çökertiyorsa, kullanıcının oyuna yine de girebilmesi.

**Bugün:** `--record` çıkış kodunu, sinyali ve süreyi kaydediyor, ama kayıt başlatma kararında kullanılmıyor. Düz
`--run`, kendini oyunla değiştirdiği için sonucu göremez.

**Tasarım**
- Yalnızca isteyen kullanır: `drstool --run @game --guard -- %command%`. Bu kipte `supervise` çalışır.
- Hızlı çökme, oyunun ilk 60 saniyede sinyalle veya hata koduyla kapanmasıdır.
- Aynı profil sürümü iki kez üst üste hızlı çökerse sonraki başlatma, son çalışan yapılandırmayı kullanır ve bildirim
  gösterir.
- Son çalışan yapılandırma, en az 5 dakika sürüp normal biten oturumun kopyasıdır. Kullanıcıya özel izinle
  `~/.local/state/drstool/known-good/` altında durur. Oturum kaydı ayar değerlerini bugün de saklamıyor, bu değişmez.

**Yapılacaklar**
- `drstool_core/launch_guard.py`: oturum geçmişinden karar veren saf işlev.
- `cli.py`: `--guard` seçeneği ve `DRSTOOL_NO_GUARD=1` ile atlama.
- Oyun kartında "Güvenli başlatma devrede" durumu, ayar farkı ve "Kilitlenme laboratuvarında ara" düğmesi.
- Profil değiştirilince sayaç sıfırlansın.

**Kabul ölçütleri**
- Karar tablosu testlidir: ilk çökme, ikinci çökme, profil değişikliği, kullanıcının oyunu kendisinin kapatması ve
  çalışan kopyanın olmaması.
- Çalışan kopya yoksa oyun ayarsız başlar, hiç başlamamazlık etmez.

**Risk:** Proton bazı oyunlarda çökmeyi 0 koduyla bitirebilir. Bu durumda koruma devreye girmez, bu sınır README'de
yazmalı. 60 saniye ve 5 dakika başlangıç değerleridir, gerçek oyunlarla ayarlanır.

### 4. Ayarın yanında etki rozeti

**Amaç:** Kullanıcının bir ayarın neden işe yaramadığını editörde görmesi.

**Bugün:** `setting_dependencies.explain` ortam değişkeni için etkin, etkisiz, ezilmiş ve bilinmiyor sonucunu
veriyor. Yalnızca `--explain-setting` komutunda kullanılıyor ve 14 kuralı var. DRS ayarlarını kapsamıyor.

**Yapılacaklar**
- Ortam değişkeni editörüne ve Etkin ayarlar sayfasına rozet ekle. Tıklayınca nedenler ve kanıt açılsın.
- `sysinfo` uygunluk bilgisi ve `driver_advisor` notlarını aynı sonuçta birleştir, üç ayrı uyarı görünmesin.
- Rozetteki "eksik değişkeni ekle" düğmesi var olan plan önizlemesini açsın.
- DRS ayarları için ortak kural ekle: NVAPI kapalıysa DRS etkisizdir.
- Kuralları en çok kullanılan değişkenlerden başlayarak genişlet. Her kural `evidence` alanını taşısın.

**Kabul ölçütleri**
- Kuralı olmayan ayarda rozet görünmez, yanlış güven verilmez.
- 100 etkin ayarlı profilde editöre yazmak yavaşlamaz.
- Rozet metni ekran okuyucuda da okunur, bilgi yalnızca renkle verilmez.

---

## Aşama 2: Ölçüm ve donanım

### 27. FLM'i CI'da gerçek Vulkan yükleyicisiyle çalıştırma

**Amaç:** FLM katmanındaki bir bozulmayı birleştirmeden önce yakalamak.

**Bugün:** CI zamanlama benzetimini çalıştırıyor ve sanitizer derlemesi yapıyor. Katman daha önce elle, lavapipe ve
`vkcube` ile denendi: `FLM_TARGET_FPS=60`, sahneyi 59 FPS'e indirdi.

**Yapılacaklar**
- `scripts/test-flm-runtime.sh`: katmanı derle, geçici klasöre kur, Xvfb altında 1000×600 `vkcube` çalıştır.
  640×480'den küçük pencereleri katman yok saydığı için boyut önemlidir.
- Üç koşu: katman kapalı, `FLM_MODE=off` ve `FLM_TARGET_FPS=60`.
- `FLM_CSV` çıktısını `frametime_csv` ile oku. Sınırlı koşunun medyanı geniş bir aralıkta olmalı, başlangıç 50–62 FPS.
- CSV ve günlüğü CI çıktısı olarak sakla.

**Kabul ölçütleri**
- Sınırlayıcı bilerek bozulunca iş kırmızı olur.
- Art arda 20 koşuda yanlış alarm yoktur. Bu görülene kadar iş birleştirmeyi engellemez.

**Sınır:** Yazılımsal sürücü sunum ölçümünü desteklemiyor. VRR ve frame generation davranışı bu işle sınanmaz.

### 9. Darboğaz teşhisi

**Amaç:** Kare süresi grafiğini "sınır nerede ve ne denenebilir" cevabına çevirmek.

**Bugün:** MangoHud kaydından GPU yükü, VRAM ve sıcaklık okunuyor. İşlemci yükü okunmuyor. Yorum yalnızca takılmaların
VRAM tepesine yakın olup olmadığını söylüyor.

**Yapılacaklar**
- `drstool_core/bottleneck.py`: kaydı kısa pencerelere böl ve her birini sınıflandır.

| Sonuç | Başlangıç kuralı |
|---|---|
| GPU sınırı | GPU yükü %95 ve üstü |
| FPS sınırlayıcı | Kare süresi, ayarlı sınırın çevresinde düz |
| VRAM baskısı | Kullanım kart kapasitesinin %95'i ve üstü, takılmalar bu pencerelerde |
| GPU boşta | GPU yükü %85'in altında ve sınırlayıcı yok: işlemci veya oyun motoru |
| Belirsiz | Sensör yok ya da kurallar çelişiyor |

- `frametime_csv` içine işlemci yükü, GPU saati ve güç sütunlarını ekle. Sütun adları gerçek MangoHud kayıtlarıyla
  doğrulansın.
- VRAM kapasitesini `sysinfo` içinde `nvidia-smi` ile oku. Bilinmiyorsa VRAM sonucu verilmesin.
- Frametime sayfasına ve oyun kartına tek cümlelik sonuç, güven düzeyi ve ilgili ayara bağlantı ekle.

**Kabul ölçütleri**
- Her sonuç, dayandığı ölçümü gösterir.
- Yapay kayıtlarla beş sonucun beşi de testlidir. En az üç gerçek kayıt örnek olarak eklenir.
- FLM kaydı sensör taşımadığı için "belirsiz" döner.

**Risk:** Ortalama işlemci yükü tek çekirdek sınırını gizler. Bu yüzden metin "işlemci sınırı" demez, "GPU tam
kullanılmıyor" der.

### 11. Oturumda GPU telemetrisi

**Amaç:** Bir çökme veya yavaşlama anında kartın sıcaklığını, gücünü ve neden yavaşladığını görebilmek.

**Bugün:** Oturum kaydı yalnızca üst bilgi tutuyor. NVML kullanılmıyor.

**Yapılacaklar**
- `drstool_core/gpu_telemetry.py`: `libnvidia-ml.so.1` kütüphanesini `ctypes` ile aç. Yeni Python bağımlılığı yok.
- Saniyede bir sıcaklık, güç, saat, VRAM ve NVML'nin "clocks event reasons" değerini oku. Eski sürücüde aynı bilginin
  "throttle reasons" adını dene.
- `--record … --telemetry` ile aç. Örnekler oturum kimliğiyle `sessions/` altında CSV olur, özet oturum kaydına girer.
- Kernel olayları penceresinde Xid anının çevresindeki 30 saniyeyi göster.
- `storage_budget` bu dosyaları saysın. Oyun raporu özeti eklesin, ham CSV'yi yalnızca kullanıcı isterse koysun.

**Kabul ölçütleri**
- Kütüphane yoksa veya hata verirse oyun etkilenmez, oturum telemetrisiz sürer.
- Sahte NVML kütüphanesiyle iki kartlı ve eksik işlevli durumlar testlidir.
- Ölçüm oyunun kare süresini belirgin değiştirmez. Bu, RTX makinede A/B kaydıyla doğrulanır.

### 30b. Oyun kartını parçalara ayırma

`GameCardWidget` 1.154 satır. Danışman, oturumlar, prefix işlemleri ve ProtonDB kısımları kendi modüllerine
(`game_card_advisor.py`, `game_card_sessions.py`, `game_card_prefix.py`, `game_card_protondb.py`) ayrılır. Kart yalnızca
seçili oyunu ve düzeni yönetir. Davranış ve metinler değişmez, `test_gui.py` aynen geçer.

### 12. Ekranı otomatik tanıma

**Amaç:** Yenileme hızı, VRR aralığı ve HDR bilgisini kullanıcıya sormadan bulmak.

**Bugün:** Pacing danışmanı dört değeri elle ister. Wayland HDR yoklaması ayrı bir sayfada var.

**Tasarım:** Her alan kaynağıyla birlikte tutulur: masaüstü, EDID veya bilinmiyor. EDID'deki aralık, VRR'ın açık
olduğunu kanıtlamaz, yalnızca ekranın bildirdiği sınırdır.

**PR 1, okuma**
- `drstool_core/display_info.py`: `/sys/class/drm` altındaki bağlı ekranları ve EDID'yi oku. Yenileme aralığını ve HDR
  bilgisini ayrıştır.
- KDE'de etkin mod için `kscreen-doctor` çıktısını kullan. Diğer masaüstleri sonra eklenebilir.
- Sistem sayfasına ekranlar tablosu ekle. Gerçek EDID dosyalarından test örnekleri oluştur, seri numaralarını sil.

**PR 2, kullanma**
- Pacing danışmanı alanları dolu gelsin ve kaynağı yazsın, kullanıcı değiştirebilsin.
- `--pacing-report --detect-display` seçeneği ekle.
- Gamescope sayfasına "Ekrandan doldur" düğmesi ekle: genişlik, yükseklik ve yenileme.
- FPS sınırı önerisi başlangıç değeri olarak sunulsun, plan önizlemesiyle uygulansın.

**Kabul ölçütleri**
- Birden çok ekranda kullanıcı ekranı seçer, ilk ekran sessizce kullanılmaz.
- Bozuk veya boş EDID hata vermez, alanlar "bilinmiyor" olur.

**Risk:** NVIDIA sürücüsünde EDID'nin sysfs'te görünmesi sürücü ayarına bağlı olabilir. RTX makinede denenmeden PR 2'ye
geçilmemeli.

---

## Aşama 3: Genel bakış ve bakım

### 18. Güncelleme bildirimi

**Amaç:** İsteyen kullanıcıya yeni DLSS, Proton, DXVK ve DRSTool sürümünü haber vermek.

**Bugün:** Her denetim düğmeyle yapılıyor. Çekme işlevleri DLL Manager ve Tool Manager içinde hazır.

**Yapılacaklar**
- `drstool_core/update_check.py`: kaynak listesi, son denetim zamanı ve sonuç önbelleği.
- Yalnızca kurulu olan bileşenleri denetle. DRSTool'un kendi sürümü 24 numaradaki GitHub sürümünden gelsin.
- Görünüm ayarlarına üç seçenek ekle: kapalı (varsayılan), haftada bir, yalnızca elle.
- Denetim açılıştan bir süre sonra arka planda çalışsın. Sonuç tek bildirim olsun. Aynı sürüm ikinci kez bildirilmesin.
- "Bu sürümü atla" seçeneği ekle. Hiçbir şey kendiliğinden indirilmez.

**Kabul ölçütleri**
- Varsayılan ayarda hiçbir ağ isteği gitmez, bu testle kanıtlanır.
- GitHub sınırı aşılırsa veya ağ yoksa hata penceresi açılmaz.

### 30c. Ana pencere kurulumunu bölme

`MainWindow.__init__` 517 satır. Üst çubuk, kenar listesi, sayfalar ve sinyal bağlantıları ayrı kurulum yöntemlerine
bölünür. Bu PR yeni panelin ekleneceği yeri açar. Açılış süresi `scripts/benchmark-scan.py` ve `perf_trace` ile önce ve
sonra ölçülür, yavaşlamamalıdır.

### 5. "Ne değişti?" paneli

**Amaç:** "Dün çalışıyordu, bugün neden farklı?" sorusunu tek sayfada cevaplamak.

**Bugün:** Sürücü değişikliği Önbellek sayfasında, ölü ayarlar linter'da, geride kalan profiller oyun kartında, DLL
durumu DLL Manager'da görünüyor.

**PR 1, toplama**
- `drstool_core/change_feed.py`: son görülen durum ile şimdiki durumu karşılaştır. Durum
  `~/.local/state/drstool/last_seen.json` içinde dursun.
- Kaynaklar:
  - Sürücü sürümü ve ona ait `driver_advisor` notları.
  - Oyunların Proton veya Wine sürümü.
  - DRSTool'un koyduğu DLL'in oyun güncellemesiyle değişmesi. `restore_preview` bu ayrımı zaten yapıyor.
  - Profilinin gerisinde kalan oyunlar ve `modernize` önerileri.
  - 18 numaradan gelen yeni sürümler.

**PR 2, arayüz**
- Oyunlar sekmesine "Ne değişti?" sayfası ve üst çubuğa sayaç ekle.
- Her satırda ne olduğu, ne zaman fark edildiği ve tek bir düzeltme düğmesi olsun.
- "Gördüm" ve "Bu türü gösterme" seçenekleri ekle.

**Kabul ölçütleri**
- İlk çalıştırmada her şey "yeni" sayılmaz, yalnızca başlangıç durumu kaydedilir.
- Taranamayan oyun "silindi" diye gösterilmez.
- 200 oyunlu sahte kitaplıkta açılış süresi belirgin uzamaz, tarama arka plandadır.

### 30d. Lutris yazma mantığını çekirdeğe taşıma

`LutrisSyncWidget` 1.043 satır. YAML'dan okuma, Gamescope seçeneklerini ayırma, sahiplik kaydı ve birleştirme planı
`drstool_core/lutris_config.py` dosyasına taşınır. Sayfa yalnızca önizleme ve onayı yönetir. Komut satırındaki
`--apply --lutris` aynı çekirdeği kullanır. 29 numaradaki YAML kuralları bu taşımanın güvencesidir.

### 6. Toplu Proton taşıma

**Amaç:** Birçok oyunu yeni Proton veya Wine sürümüne tek seferde geçirmek ve tek adımda geri dönebilmek.

**Bugün:** `version_usage.migration_preview` hangi dosyada neyin değişeceğini söylüyor, yazmıyor.

**PR 1, çekirdek**
- `drstool_core/runner_migration.py`: plan, uygulama ve geri alma.
- Steam `CompatToolMapping`, Lutris `wine.version`, Heroic `wineVersion` ve Bottles `Runner` için yazıcılar.
- Heroic'te ad ile birlikte `bin` yolu ve tür de değişmeli. Yalnız adı yazmak eski sürümü çalıştırmaya devam eder.
- Bütün dosyalar tek `file_transactions` işleminde yazılsın. Biri başarısız olursa hiçbiri değişmesin.
- `drstool --migrate-runner ESKİ YENİ [--dry-run] [-y]` komutu ekle.

**PR 2, arayüz**
- Tool Manager'da "Oyunları taşı…" düğmesi, sürüm silinirken de aynı öneri.
- Oyun listesi, işaret kutuları, fark önizlemesi ve tek "Geri al" bildirimi.
- Steam açıksa var olan kapatma akışını kullan.

**Kabul ölçütleri**
- Yazmanın ortasında kesilen işlem sonraki açılışta tutarlı hale gelir.
- Hedef sürüm o başlatıcıda kurulu değilse taşıma engellenir.
- Prefix'e dokunulmaz. Eski sürüme dönmenin prefix'i geri çevirmediği kullanıcıya söylenir.

### 22. Tam yedek ve makine taşıma

**Amaç:** Yeni bir makinede DRSTool'u birkaç dakikada aynı duruma getirmek.

**Bugün:** Dışa aktarma profil düzeyinde. Oyun bağları, kişisel katalog, tarifler ve ayarlar taşınmıyor.

**PR 1, tek dosya**
- `drstool_core/full_backup.py`: şema sürümü ve SHA-256 listesi taşıyan zip.
- İçerik: profiller, oyun bağları, kişisel katalog, tarifler, `dxvk/` dosyaları, `flm.conf`, favoriler ve görünüm.
- Dışarıda kalanlar: önbellekler, DLL yedekleri, oturumlar, taslak ve `/etc/lutris-game-tune.conf`. Liste arayüzde
  görünsün.
- İçe aktarırken bölüm bölüm "birleştir", "değiştir" veya "atla" seçilsin. Önce mevcut durumun yedeği alınsın.
- Oyun bağlarında makineye özgü dosya yolları ve "yazıldı" bilgisi silinsin, yalnızca profil bağı kalsın.
- Ev klasörü `~` olarak yazılsın. Kütüphane yükleyen değişkenler paylaşım kodundaki gibi işaretlensin.
- `drstool --backup DOSYA` ve `--restore-backup DOSYA [--dry-run]` komutları ekle.

**PR 2, klasöre yansıtma**
- Seçilen klasöre her profil ayrı dosya olacak şekilde yazılsın. Kullanıcı bu klasörü git veya Syncthing ile taşır.
- DRSTool uzak depoya kendisi göndermez. Klasör dışarıda değişirse var olan dış değişiklik şeridi açılsın.

**Kabul ölçütleri**
- Yedek al, boş ev klasörüne yükle, yeniden yedek al: iki yedeğin içeriği aynıdır.
- Bozuk veya yolu dışarı taşan zip reddedilir, hiçbir dosya değişmez.

---

## Aşama 4: İçerik ve ekosistem

### 16. Tarifleri düzenleme ve paylaşma

**Amaç:** Tarifi kullanıcının da yönetebildiği ve paylaşabildiği bir içerik haline getirmek.

**Bugün:** Editördeki değişiklik "Kendi tarifim" olarak kaydedilebiliyor ve `recipes.json` içinde duruyor. Arayüzde
düzenleme, silme ve paylaşma yok, kişisel tarif donanım koşulu taşıyamıyor. 13 yerleşik tarif Python kodunda.

**PR 1, veri biçimi**
- `drstool_core/recipes.py` ve `data/recipes.json`: yerleşik tarifleri veriye taşı.
- Koşullar sabit bir sözlükten seçilsin: en eski GPU nesli, Vulkan uzantısı, Wayland, iki GPU, ntsync, sürücü aralığı.
  Veri dosyası kod çalıştıramaz.
- Eski kişisel tarifler geçiş adımıyla okunsun.

**PR 2, arayüz**
- Düzenle, çoğalt, sil, dosyaya aktar ve dosyadan al.
- Paylaşım kodu: `DRSTOOLR1:`. İçe aktarırken profil kodundaki güvenlik incelemesi aynen çalışsın.

**Kabul ölçütleri**
- 13 tarifin ürettiği işlemler taşımadan önce ve sonra her örnek sistem için aynıdır.
- Katalogda olmayan değişken içeren tarif kullanıcıya gösterilir. Bugün ayıklanıyor ve yalnızca terminale yazılıyor.

### 17. Uygulamadan bağımsız katalog güncellemesi

**Amaç:** Yeni bir Proton değişkenini, DRSTool güncellemesi beklemeden açıklaması ve kurallarıyla getirmek.

**Bugün:** Katalog uygulamayla geliyor. Upstream drift yeni adları buluyor ve kişisel kataloğa eklenebiliyor, ama
açıklama, çeviri ve bağımlılık kuralları gelmiyor.

**PR 1, paket ve yükleyici**
- Paket: ayar, değişken, bayrak, tarif, sürücü notu, uyumluluk, bağımlılık ve çeviri dosyaları. Yanında şema, tarih, en
  düşük DRSTool sürümü ve dosya özetleri.
- Düzenli ifade içeren günlük ve çökme kuralları ilk sürümde pakete girmesin. Kötü bir ifade arayüzü kilitleyebilir.
- `catalog.py` ile veri dosyasını doğrudan okuyan `compatibility`, `setting_dependencies` ve `driver_advisor` tek bir
  yol bulucudan geçsin. Seçim sırası: geçerli en yeni paket, sonra yerleşik katalog.
- Sürüm hattı paketi üretip imzalasın. Doğrulama `ssh-keygen -Y verify` ile yapılsın, açık anahtar DRSTool içinde
  gelsin. İmza doğrulanamazsa paket kullanılmasın.

**PR 2, arayüz ve komut**
- Upstream drift sayfasına "Katalog güncelle" ekle: tarih, eklenenler, değişenler ve geri dönüş.
- `drstool --catalog-status`, `--catalog-update` ve `--catalog-rollback` komutları.
- Yeni katalog yeniden başlatınca geçerli olsun.

**Kabul ölçütleri**
- Bozuk, imzasız, eski veya uyumsuz paket yerleşik kataloğa zarar vermez.
- Paket silinince uygulama ilk haline döner.
- `CatalogTests` aynı denetimleri paket için de çalıştırır.

### 15. OptiScaler yöneticisi

**Amaç:** OptiScaler'ı elle dosya kopyalamadan kurmak, güncellemek ve iz bırakmadan kaldırmak.

**Bugün:** Kurulu olan algılanıp gösteriliyor. Katalogda `PROTON_USE_OPTISCALER` ve iki yardımcı değişken var. DLL
Manager oyuna yeni dosya eklemiyor, bu bilinçli bir kural.

**Tasarım**
- **Yol A, önerilen:** Proton sürümü destekliyorsa değişkenle aç. Dosya kopyalanmaz.
- **Yol B:** Desteklemiyorsa dosyaları oyunun exe klasörüne kur. DLSS güncellemesinden ayrı bir ekran ve ayrı onay
  ister.

**PR 1, Yol A ve denetim**
- Oyun kartında durum, uygun yol ve engeller.
- Anti-cheat bulunan oyunda iki yol da kapalı olsun, "yine de kur" seçeneği olmasın.

**PR 2, Yol B**
- `drstool_core/optiscaler.py`: yalnızca resmi GitHub sürümü, bilinen özetle doğrulama ve sınırlı arşiv açma.
- Exe klasörünü öner, kullanıcı onaylasın. Unreal oyunlarında `Binaries/Win64` aranmalı.
- Seçilen ad (`dxgi.dll`, `winmm.dll` ve diğerleri) klasörde varsa üzerine yazma, başka ad öner.
- Gereken `WINEDLLOVERRIDES` değeri profile plan önizlemesiyle eklensin ve var olan değerle birleştirilsin.
- Kurulum `file_transactions` günlüğüyle yapılsın. Kaldırma eklenen dosyaları silsin, kullanıcının değiştirdiği
  `OptiScaler.ini` dosyasını sorsun.

**Kabul ölçütleri**
- Kur ve kaldır sonunda klasör ilk haliyle aynıdır.
- Yarıda kesilen kurulum Recovery Center'da görünür ve geri alınır.
- Lisans ve kaynak bağlantısı kurulumdan önce gösterilir.

**Arşiv biçimi:** Sürümler `.7z` olarak yayımlanıyor ve GitHub her dosya için SHA-256 veriyor (0.9.3 - 0.9.5). Açma işini
`safe_archive.extract_7z` yapıyor: `bsdtar` (libarchive) arşivi tar akışına çevirir ve var olan yol, tür ve boyut
denetimlerinden geçer; yoksa 7-Zip, önce listesi denetlenerek kullanılır. İkisi de yoksa ekran bunu söyler.

### 19. Topluluk profil deposu

**Amaç:** Bir oyun için başkalarının denediği profili bulmak.

**Bugün:** Paylaşım kodu ve riskli değişken uyarısı var. Ortak bir liste yok.

**PR 1, depo (ayrı bir GitHub deposu)**
- Her profil ayrı JSON: oyun, GPU nesli, sürücü, Proton sürümü, tarih, açıklama ve kaynak.
- CI her öneriyi denetlesin: şema, linter ve riskli değişkenler. Kütüphane yükleyen değişkenler hiç kabul edilmesin.
- Birleşince arama dizini üretilsin ve 17 numaradaki yöntemle imzalansın.

**PR 2, okuma**
- Oyun kartına "Topluluk profilleri" ekle. Dizin yalnızca düğmeyle indirilsin.
- GPU nesline ve Proton sürümüne göre süz. İçe aktarma var olan paylaşım kodu incelemesinden geçsin.

**PR 3, gönderme**
- DRSTool dosyayı hazırlasın, kullanıcı içeriği görsün ve tarayıcıda GitHub öneri sayfası açılsın. DRSTool adına hesapla
  işlem yapılmaz.

**Kabul ölçütleri**
- Depoya erişilemezse oyun kartı normal çalışır.
- Kişisel bilgi (ev yolu, kullanıcı adı, makine adı) gönderilecek dosyada bulunmaz, bu testlidir.

**Risk:** Teknik iş biter, denetim emeği sürer. Depo önce yalnızca senin eklediğin 10–15 profille açılmalı, ilgi
görürse gönderme eklenmeli.

---

## Aşama 5: Dağıtım

### 25. AppImage

**Amaç:** PySide6 kurmadan tek dosyayla denemeyi sağlamak.

**Bugün:** ebuild, PKGBUILD, pip ve `install.sh` var. PySide6 dağıtımda yoksa yaklaşık 300 MB'lık özel ortam kuruluyor.

**Yapılacaklar**
- Taşınabilir Python tabanıyla AppImage üret. Kullanılmayan Qt modüllerini çıkar, Wayland eklentisini koru.
- 24 numaradaki sürüm hattına ekle, `SHA256SUMS` listesine koy.
- **En önemli iş, ortam temizliği:** AppImage'ın `LD_LIBRARY_PATH`, `PYTHONHOME`, `QT_PLUGIN_PATH` gibi değerleri başlatılan
  oyuna, Steam'e, `pkexec` ve `nvidia-smi` komutlarına geçmemeli. Tek bir alt süreç yardımcısı bunu sağlasın.
- Oyuna yazılan satır geçici bağlama yolunu değil, `$APPIMAGE` dosyasının yolunu kullansın.
- FLM ve lutris-game-tune kaynakları pakette bulunsun, kurulumları bugünkü gibi ayrı kalsın.

**Kabul ölçütleri**
- Güncel Ubuntu LTS, Fedora ve Arch üzerinde açılır.
- `--run` ile başlatılan sürecin ortamında AppImage'a ait değişken yoktur, bu testlidir.
- AppImage taşınırsa oyun kartı bozuk yolu gösterir ve düzeltmeyi önerir.

---

## Karar bekleyenler

Aşama 0 ve 1 bu kararları beklemez. Yanıt gelmezse varsayılan uygulanır, yalnızca 19 numara bekler.

| Konu | Madde | Varsayılan |
|---|---|---|
| İlk sürüm etiketi ve `experimental` dalının `main` dalına birleşmesi | 24 | Aşama 0 bitince, senin onayınla |
| Katalog imza anahtarı nerede dursun | 17 | GitHub Actions gizli değeri. Daha güvenlisi, anahtarın yalnızca sende durması ve paketi elle imzalaman |
| OptiScaler dosya kurulumu (Yol B) yapılsın mı | 15 | Yapıldı (24 Aralık 2026 kararı) |
| Topluluk deposu açılsın mı, kim denetlesin | 19 | Açılmaz, senin kararını bekler |

## Gerçek donanımda denenecekler

Bulut ortamında NVIDIA kart yok. Şu denemeler senin RTX makinende yapılmalı:

| Madde | Deneme |
|---|---|
| 1 | Steam, Lutris ve Heroic'ten birer oyunu canlı satırla başlat |
| 7 | Bir Proton oyununda doğrulama bildirimini Canlı süreç sayfasıyla karşılaştır |
| 2 | `--guard` ile oyunu başlat, Steam'in oyunu "çalışıyor" göstermeye devam ettiğine bak |
| 9 | GPU sınırlı, FPS sınırlı ve VRAM'i dolu birer MangoHud kaydı al |
| 11 | Telemetri açık ve kapalıyken aynı sahnede üçer kayıt al |
| 12 | Ekranın EDID'si `/sys/class/drm` altında görünüyor mu, bildirilen VRR aralığı doğru mu |
| 15 | OptiScaler'ı tek oyunculu bir oyunda kur ve kaldır |

## Kapsam dışı

Listeden seçilmeyen maddeler: 3, 8, 10, 13, 14, 21, 23, 26, 28. Planı etkileyen sonuçları:

- **3 seçilmediği için** telemetri ve `--guard` arayüzden değil, başlatma satırından açılır.
- **21 seçilmediği için** geri alma özellik bazında kalır. 6 numara kendi işlemini tek adımda geri alır.
- **26 seçilmediği için** yukarıdaki donanım denemeleri elle yapılır.
- **28 seçilmediği için** `--run` PySide6'yı yüklemeye devam eder. 1 numara başlatma süresini uzatmamalıdır.

## Dış kaynaklar

- Heroic değişkenleri: [ludusavi, `heroic.rs`](https://docs.rs/crate/ludusavi/0.31.0/source/src/wrap/heroic.rs)
- Lutris ortamı: [`lutris/game.py`](https://github.com/lutris/lutris/blob/master/lutris/game.py)
- Saat sınırlama nedenleri: [NVML başvuru belgesi](https://docs.nvidia.com/deploy/nvml-api/api/group__nvmlClocksEventReasons.html)
- OptiScaler kurulumu: [Manual Installation](https://github.com/optiscaler/OptiScaler/wiki/Manual-Installation)
- SSH imzaları: [SSH signatures](https://www.agwa.name/blog/post/ssh_signatures)
- Python AppImage: [Bundling Python apps](https://github.com/AppImage/AppImageKit/wiki/Bundling-Python-apps)
