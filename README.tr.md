> **v3 yerel kurulum:** Gentoo/OpenRC için önce `bash scripts/gentoo-local-install.sh --check` komutunu kullanın. Bu arşivi kurmak için yalnızca uzak git HEAD çeken `drstool-9999.ebuild` dosyasına güvenmeyin; bu ebuild yerel değişiklikleri içermeyebilir.

# DRSTool

> ⚠️ **Riski size aittir.** DRSTool GPU sürücü ayarlarını ve isteğe bağlı olarak sistem ayarlarını değiştirir. Kullanmadan önce [Sorumluluk reddi](DISCLAIMER.tr.md) dosyasını okuyun.

**DRSTool**, [dxvk-nvapi](https://github.com/jp7677/dxvk-nvapi) ve NVIDIA DRS (Driver Registry Settings) profilini yapılandırmak için PySide6 (Qt6) tabanlı bir arayüzdür. Ayrıca Wine, Proton, DXVK, VKD3D-Proton, Gamescope ve NVIDIA'ya özgü ayarlar için ortam değişkeni üreticileri içerir. Sonucu doğrudan bir Lutris, Steam, Heroic veya Bottles oyun yapılandırmasına, bir `dxvk.conf` dosyasına ya da bağımsız bir başlatıcıya yazabilir; ayarların gerçekten işe yaradığını doğrulamak için tanılama araçları (linter, canlı süreç kontrolü, log görüntüleyici, frametime analizi) içerir.

İngilizce sürüm: [README.md](README.md)

![DRSTool](assets/drstool.png)

## Başlatma danışmanı

Oyun kartındaki **Başlatma danışmanı** üç salt okunur araç sunar. Başlatma öncesi denetim engelleyici sorunları arar, kare zamanlaması raporu VRR ve MFG davranışını değerlendirir, uyumluluk denetimi ise ayarları bilinen çalışma zamanı sürümleriyle karşılaştırır. Sürümü veya derleme kaynağı bilinmeyen bir çalışma zamanı için uyumsuzluk kararı verilmez. Araçlar ayarları otomatik olarak değiştirmez ve komut satırından JSON raporu üretir.

```bash
drstool --preflight "Gaming" -- /path/to/game-launcher
drstool --pacing-report "Gaming" --base-fps 65 --refresh 240 --vrr-min 72 --vrr-max 240
drstool --pacing-report "Gaming" --base-fps 65 --detect-display        # yenileme hızı ve VRR aralığı bağlı ekrandan
drstool --compat-check "Gaming" --dxvk-version 3.0 --dxvk-build upstream
```

`--preflight`, doğrulanmış engellerde ve `--strict` seçildiğinde uyarılarda 1 çıkış kodu döndürür. `--compat-check`, bir ayar verilen sürüm ve derleme kaynağı bilgisiyle açıkça uyumsuzsa 1 döndürür. `--pacing-report`, FLM ve GPU ayarlarına dokunmaz. Kare üretimi çarpanı ile ekrana sunulan FPS, bir FPS sınırından çıkarılmaz.

## Bileşenler

| Bileşen | Yol | Açıklama |
|---|---|---|
| DRSTool arayüzü | `DRSTool.py`, `drstool_gui/` | Ana uygulama (giriş betiği + PySide6 paketi, her sayfa / özellik için bir modül): DRS ayarları, ortam değişkenleri, Gamescope bayrakları, profiller, başlatıcı senkronizasyonu, tanılama |
| vk_flip_meter (FLM) | `vk-flip-meter-main/` | VRR panellerde kare sıralaması (frame pacing) ve hassas FPS sınırlayıcısı sağlayan Vulkan katmanı. Ayrıntılar için [README](vk-flip-meter-main/README.tr.md) |
| lutris-game-tune | `lutris-game-tune-main/` | Lutris için oyun öncesi/sonrası sistem ayarları, CCD/CCX çekirdek izolasyonu ve daha düşük nice değeriyle oyun başlatma (C sarmalayıcı — setuid ya da polkit, aşağıya bakın — + Bash) |
| drstool_core | `drstool_core/` | Arayüzün ve komut satırının kullandığı Qt'siz kod: katalog (DRS ayarları, ortam değişkenleri, Gamescope bayrakları … `drstool_core/data/` altında JSON), paylaşım kodları, Steam `shortcuts.vdf`, oyun / DLL bulma, yedekli DLL değiştirme (`tests/` altında birim testli) |
| Paketleme | `drstool-9999.ebuild`, `packaging/arch/PKGBUILD`, `pyproject.toml`, `scripts/build-appimage.sh` | Gentoo live ebuild (`games-util/drstool`), Arch `drstool-git` PKGBUILD, pip / pipx kurulumu, AppImage |

## Özellikler

### DRS Ayarları
- Açıklamalı, kategorilere ayrılmış NVIDIA DRS ayarları
- GPU mimarisi seçici (`DXVK_NVAPI_GPU_ARCH` değerini ayarlar)
- Uygulamadan önce ortaya çıkacak komut/ortamın önizlemesi

### Ortam Değişkenleri
Ortam sekmesi aşağıdaki gruplarda 405 değişkeni kapsar:

- **DXVK** (`DXVK_HUD` bayrak tablosu ve `DXVK_CONFIG` anahtar seçici dahil)
- **DXVK çatalları**: d7vk, dxvk-low-latency, dxvk-gplasync-lowlatency, DXVK-Sarek (hangi Proton çatalına ait olduğu etiketli)
- **VKD3D-Proton** (`VKD3D_CONFIG` onay kutusu tablosu ve hata ayıklama/profil değişkenleri)
- **DXVK-NVAPI** (DRS ayarları, Vulkan Reflex katmanı, günlükleme, NGX hata ayıklama seçenekleri)
- **Proton** ve **Wine**; Proton-GE, Proton-EM, Proton-CachyOS ve Proton-DW'ye özgü bayraklar dahil
- **NVIDIA** `__GL_*` ve `__NV_*` değişkenleri, PRIME / hibrit GPU ayarları
- **NVIDIA Smooth Motion** (NVPresent katmanı) ve **lsfg-vk** kare üretimi
- **Wayland girdi** bayrakları ve AMD dışı oyun optimizasyon bayrakları

Sabit değer kümesi olan değişkenler onay kutusu veya açılır liste olarak, serbest biçimli değerler ise metin alanı olarak gösterilir.

### Gamescope
Bayrak kataloğundan (ölçekleme, kare sıralaması, girdi, oturum seçenekleri) `gamescope` komut satırları üretir. *Ekrandan doldur*, bağlı bir ekranın çözünürlüğünü ve yenileme hızını girer.

### Gezinme ve günlük yardımcılar
- **Ctrl+K** tüm DRS ayarlarında, ortam değişkenlerinde, GPU mimarilerinde, oyunlarda, profillerde ve araç sayfalarında arar; **Ctrl+F** geçerli listeyi filtreler; **Ctrl+1…7** üst sekmeleri değiştirir; **Ctrl+D** favori ekler/çıkarır, oyunu listenin üstüne sabitler
- Bütün aramalar kelimeleri her sırada kabul eder, büyük/küçük harfe ve Türkçe karakterlere bakmaz (`golge` yazınca *Gölge* bulunur). Filtre kutusunda **Enter** ilk eşleşmeyi açar, **↓** listeye geçer
- **Ctrl+S** geçerli profili hemen kaydeder; ardından çıkan bildirimde *Geri al* bulunur. Profil yüklü değilse ve **Ctrl+Shift+S** ile bir ad sorar. Her kayıttan önce değişiklikleri görmek isterseniz bunu *Görünüm* penceresinden açabilirsiniz
- **Kaydedilmemiş düzenlemeler** çökme, oturum kapanması veya programı profilsiz kapatma durumunda kaybolmaz: sonraki açılışta *Bırak* düğmesiyle birlikte geri gelir
- DRS veya Ortam listesinde bir girdiye **sağ tıklayarak** onu kopyalayabilir, duraklatabilir veya kaldırabilirsiniz; **Del** seçili olanı kaldırır. Açık girdi kayıtlı profilden farklıysa yanındaki *↺ Kayıtlı: …* kayıtlı değeri geri getirir
- **Etkin ayarlar** (Ctrl+E veya *Başlatma komutu* yanındaki sayılara tıklama) başlatma komutundaki her şeyi tek sayfada listeler: bir girdiyi açabilir, kaldırabilir veya işaretini kaldırıp **duraklatabilirsiniz**. Duraklatılan girdi komuttan çıkar ama değeri siz sürdürene, başka bir profil yükleyene veya programı kapatana kadar saklanır
- **Etki rozeti**: değer verilmiş bir değişkenin ya da DRS ayarının yanında ve *Etkin ayarlar* sayfasındaki bir sütunda görünür: *Etkisiz*, *Eziliyor*, *Burada desteklenmiyor*, *Sürücü notu*, *Duruma bağlı* veya *Bilinen engel yok*. Bağımlılık kurallarını, sistem yoklamasını ve sürücü notlarını tek sonuçta birleştirir. Tıklayınca nedenler ve kaynakları açılır; eksik değişken önizlemeden sonra eklenebilir. Kuralı olmayan ayarda rozet görünmez ve hiçbir rozet oyunun ayarı kullandığını kanıtlamaz
- **Ctrl+P** veya üst çubuktaki profil adına tıklama her sayfadan profil değiştirir
- Sayfaya yer gerektiğinde **F8** başlatma komutunu katlar, **F9** yan listeyi gizler
- **F1** (veya Ctrl+/) klavye kısayolu sayfasını, **Ctrl+,** *Appearance* penceresini açar. Ctrl+K boşken en son seçtiklerini en üstte gösterir ("son kullanılanlar")
- **Toast bildirimleri**: her durum mesajı (kaydedildi, kopyalandı, uygulandı, geri alındı, hatalar) sağ altta, başlatma komutunun üstünde de belirir; imleç üstündeyken kaybolmaz. Lutris YAML, Steam, Heroic, Bottles veya `dxvk.conf` yazımından sonra toast'ta o yazım için alınan yedeği geri koyan bir **Undo** düğmesi olur (dosya bu arada tekrar değiştiyse reddeder)
- **Arka plan görevleri**: DLL Manager, Upstream drift, Cache taraması, Game hints ve ProtonDB indirmesi menüde (⚙ › Arka plan görevleri) son ilerleme satırıyla listelenir; bir görev çalışırken veya başarısız olduğunda üst çubukta gösterge çıkar; bir satıra tıklayınca ilgili sayfaya gidilir. Birkaç saniyeden uzun süren veya başarısız olan görevler toast, pencere önde değilse masaüstü bildirimi (`notify-send`, yoksa `gdbus`) üretir
- **Oturumu hatırlama**: son profil, *Only set* / *Favorites* çipleri, seçili DRS ayarı / değişken ve açık araç veya sync sekmesi açılışta geri gelir (Appearance'tan kapatılabilir)
- **Appearance** (⚙ › Görünüm, Ctrl+,): koyu veya açık tema, vurgu rengi (yeşil, mavi, camgöbeği, mor, turuncu, kırmızı, pembe), liste yoğunluğu (compact / default / spacious) ve %70–200 arası arayüz ölçeği. Değerler açılışta okunur; *Save & restart* kaydedilmemiş değişiklikler için sorduktan sonra yeniden başlatır. Vurgu rengi varsayılanda yeşil olan "ok" durumlarını da boyar
- **Klavye ve ekran okuyucu**: Tab / Shift+Tab üst çubuğa da ulaşır, odaktaki kontrolü bir odak halkası gösterir; kontroller ilk gösterildiklerinde metinlerinden, placeholder'ından, etiketinden veya tooltip'inden erişilebilir ad alır
- "Only set" ve "Favorites" çipleri listeleri ayarlanmış ya da yıldızlanmış olanlarla sınırlar; "New" son katalog güncellemesinin eklediği değişkenleri gösterir
- **Lint** düğmesi tüm yapılandırmayı birbiriyle çelişen kombinasyonlara karşı kontrol eder (aşağıda Linter). Artık DRS'i de biliyor: RTX 50 öncesi kartta Multi-Frame Generation, RTX 40 öncesinde Frame Generation, GTX'te DLSS, gerçek karttan yeni / onunla aynı GPU arch taklidi, Custom modu olmadan DLSS-SR Scaling, yalnızca Dynamic modda çalışan DLSSG ayarları, Frame Generation üstüne Smooth Motion
- **Geri al / yinele** (Ctrl+Z, Ctrl+Shift+Z / Ctrl+Y, üst çubuktaki düğmeler): DRS ayarları, arch, ortam değişkenleri ve gamescope'taki her değişiklik bir adımdır — profil yükleme, içe aktarma, tarifler, lint düzeltmeleri ve *Reset* dahil. Tek alana yazmak tek adımda birleşir. Undo'nun yanındaki ok son 30 adımı listeler; birine tıklayınca oraya atlar
- **Kaydedilmemiş değişiklik işareti artık kesin**: editörü kayıtlı profille karşılaştırır, yani kayıtlı hâle geri alınca işaret kalkar. Üst çubuktaki profil adına tıklayınca farkları görür, *Revert to saved* ile kayıtlı hâle dönersiniz
- **Launch line içe aktarma** (Ctrl+Shift+V, Copy all ▾ menüsü ya da metni pencereye sürükleyip bırakma): Steam launch options, bir shell parçası, `export` satırları veya çıplak bir `DXVK_NVAPI_DRS_SETTINGS` değeri yapıştırın. DRS çiftlerini (sayı yazımı ne olursa olsun), GPU arch'ı, `env -u`'yu, gamescope bayraklarını ve `mangohud`'u çözer; `prime-run` ve `strangle N`'i ortam değişkeni karşılıklarına çevirir; dışarıda bıraktığı sarmalayıcıları ve oyun argümanlarını raporlar. İşaretlenebilir önizleme her öğe için +yeni / ~değişiklik / =aynı gösterir, Birleştir ya da Değiştir seçilir ve uygulamadan önce sonucun **lint tahmini** görünür
- **Launch line'ı açıkla** (Copy all ▾ menüsü, Ctrl+K): mevcut çıktı katalog açıklamalarıyla parça parça çözülür; *Copy explanation* foruma yapıştırılabilecek bir Markdown listesi verir
- **✦ Recipes / Tarifler** (Ctrl+R): hazır paketler — DLSS en yeni modeller, DLAA zorla, Multi-Frame 4x, DLSS göstergesi, Vulkan için Reflex, Smooth Motion, Wayland ya da gamescope ile HDR, daha az shader takılması, hibrit laptopta dGPU, NTSync, düşük gecikmeli DXVK. Her biri bu makinenin gereksinimi karşılayıp karşılamadığını ve ne kadarının zaten uygulandığını gösterir, aynı önizleme + lint tahminiyle açılır. Değerler katalogla doğrulanır, uymayanlar adıyla gösterilir. *Çoğalt*, *Düzenle* ve *Düzenleyici değişikliklerini kaydet* ile en eski GPU nesli ya da sürücü aralığı gibi koşulları olan kendi tariflerinizi oluşturursunuz (`~/.config/drstool/recipes.json`); bunları `DRSTOOLR1:` kodu veya dosya olarak paylaşabilirsiniz. İçe aktarılan tarif, profil kodlarıyla aynı incelemeden geçer: hangi kodun yükleneceğini belirleyen değişkenler siz işaretlemedikçe alınmaz
- Katalog dışındaki değişkenler ve DRS ID'leri (içe aktarma veya elle düzenlenmiş profillerden) kenar çubuğunda kendi gruplarını alır — *Custom (not in catalog)* / *Custom IDs* — böylece düzenlenebilir ve silinebilir kalırlar
- GPU Arch: bu makinedeki kart **◆ your GPU** ile işaretlenir; detay sayfası seçilen taklidin gerçek karttan eski mi, yeni mi, aynı mı olduğunu söyler

### Profiller
- Tam profilleri (DRS ayarları + ortam değişkenleri) kaydetme ve yükleme
- Profile sağ tık (veya *More ▾*): Yeniden adlandır, Çoğalt, Editörle karşılaştır, Dosyaya dışa aktar, Dosyadan içe aktar (tek profil dışa aktarımı ya da bütün bir `profiles.json`; isim çakışmalarına sonek eklenir)
- **Paylaşım kodları**: *Copy share code* (profil menüsü ya da editörün o anki hâli için *Copy all ▾*) bütün profili tek satırlık bir metin olarak, `DRSTOOL1:…`, panoya koyar; sohbete ya da foruma yapıştırılabilir. Ev klasörünüz `~` olarak yazılır ve içe aktarırken alanın ev klasörüne dönüşür. *Import share code…* (profil menüsü, Ctrl+K ya da doğrudan Ctrl+Shift+V / sürükle-bırak — paylaşım kodu, çevresinde başka metin olsa ya da birkaç satıra bölünmüş olsa da kendiliğinden tanınır) içeriği ve *bu* makine için linter sonucunu gösterir, bir ad sorar. Hangi kütüphanenin ya da katmanın yükleneceğini değiştiren değişkenler (`LD_PRELOAD`, Vulkan katman / ICD yolları, …) ve kabuk sözdizimi içeren değerler işaretlenir; siz onaylamadıkça alınmaz
- XDG uyumlu depolama: `$XDG_CONFIG_HOME/drstool/` (varsayılan `~/.config/drstool/`), atomik yazma
- **Geçmiş** (Profiller → History): `profiles.json` her üzerine yazıldığında veya silindiğinde `drstool/history/` altına anlık görüntü (son 60) alınır. Anlık görüntülerde gezinebilir, bir profili güncel hâliyle karşılaştırabilir, tek profili ya da dosyanın tamamını geri yükleyebilirsiniz. İkinci alt sekme Lutris YAML'larının (ve Steam / Heroic / Bottles dosyalarının) yanındaki `.bak` yedeklerinde diff ile gezinip tek tıkla geri yükler; üçüncüsü iki profili (veya mevcut editör durumunu) karşılaştırır
- **.nip içe aktarma** (Profiller → Import .nip): NVIDIA Profile Inspector dışa aktarımını `DXVK_NVAPI_DRS_SETTINGS` çiftlerine çevirir ve editöre uygular (yalnızca DWORD değerler); bilinen ayarlar adıyla tanınır ve değerleri katalogdaki yazımla saklanır, böylece editör düğmeleri doğru yanar
- **Dış değişiklikler**: `profiles.json` veya seçili Lutris YAML'ı DRSTool dışında değiştirilirse (başka bir örnek, bir betik, Lutris'in kendisi) bir şerit çıkar: *Yeniden yükle / Birleştir* (profiller) ya da *Önizlemeyi yenile / DRSTool'a yükle* (Lutris). Tespit içerik tabanlıdır; DRSTool'un kendi yazmaları ve sade bir `touch` şeridi tetiklemez

### Oyunlar
**Games** sekmesi (Ctrl+4) DRSTool'un bulduğu tüm oyunları — Steam, Lutris, Heroic, Bottles ve DLL Manager'a eklenen klasörler — başlatıcıya göre gruplanmış olarak listeler; sağda oyuna bağlı profil görünür (⟳ = oyunda profilin eski bir sürümü var). Filtre kutusu oyun ve profil adlarında arar. Bir oyun seçildiğinde, başka sayfalara dağılmış bilgileri bir araya getiren **oyun kartı** açılır: Karttaki **OptiScaler…**, OptiScaler'ı Proton üzerinden açar veya kapatır (Proton-GE, Proton-CachyOS 11): neyin engel olduğunu söyler, ardından önizlemeyle bağlı profilde `PROTON_USE_OPTISCALER` ayarlar. OptiScaler'ı Proton indirir, oyun klasöründe hiçbir dosya değişmez. Bunu yapamayan sürümler için aynı penceredeki **Oyun klasörüne kurulum…**, en yeni OptiScaler sürümünü GitHub'dan indirir, SHA-256 özetini denetler, ne ekleyeceğini gösterir ve oyun programının yanına kopyalar. Oyunun dosyaları hiçbir zaman değiştirilmez, gereken `WINEDLLOVERRIDES` girdisi önizlemeyle bağlı profile eklenir; **Kaldır…**, yarıda kesilen kurulumda da klasörü ilk haline döndürür. Hile önleyici bulunan oyunda iki yol da kapalıdır.

| Kutucuk | Gösterdiği |
|---|---|
| **Profile** | bağlı profil, oyunun bu profille güncel olup olmadığı, en son ne zaman ve hangi dosyaya yazıldığı; profil bağlama / bağı kaldırma, *Write to game* (oyunun senkronizasyon sekmesi üzerinden, her zamanki yedekle yazar; editörde oyunun bağlı profilinden başka bir şey yüklüyse sorar: *editörü olduğu gibi yaz* ya da *bağlı profili yükleyip yaz* — editördeki iş sessizce ezilmez), *Load in editor* |
| **Proton / Wine** | başlatıcıda seçili sürüm (Steam `CompatToolMapping`, Lutris `wine.version`, Heroic `wineVersion`, bottle runner'ı) ve Proton prefix'lerinde prefix'i en son çalıştıran sürüm |
| **DLSS / DXVK** | oyun klasöründeki DLSS SR / RR / FG ve Streamline sürümleri, Wine prefix'indeki DXVK / vkd3d-proton / dxvk-nvapi (Proton sağlıyorsa "from Proton"), anti-cheat uyarısı |
| **Last frametime capture** | oyunun çalıştırılabilir dosyalarından birinin adını taşıyan en yeni MangoHud kaydının (MangoHud `output_folder`, `MANGOHUD_CONFIG` ya da `MangoHud.conf`'tan) veya oyun için seçilen dosyanın ortalama FPS, %1 / %0.1 low, p99 frametime ve takılma değerleri; *Open in Frametime* |
| **Last log errors** | oyunun en yeni `steam-<appid>.log` / DXVK / vkd3d logundaki bilinen sorunlar (Logs sayfasıyla aynı kurallar) ve son hata satırları; *Open in Logs* |
| **ProtonDB** | tier, trending ve en iyi bildirilen tier; oyun açıldığında kendiliğinden bakılır (bir hafta önbellekte). Steam'de olmayan oyun adıyla aranır; net bir eşleşme alınıp hatırlanır, yoksa kutuya appid yazmanız istenir. *Fetch* her zaman çalışır; appid kutusunda Enter, yazılan appid'yi getirir |

Kart yalnızca dosya okur; *Fetch*'e basmadıkça hiçbir şey indirilmez.

**▶ Oyna** (bu sekmede F5) bir Steam, Lutris veya Heroic oyununu kendi başlatıcısı üzerinden başlatır. Profilinde oyuna henüz yazılmamış değişiklikler varsa DRSTool önce onları yazmayı önerir.

**Steam'in dosyaları yazılırken Steam kapalı olmalıdır.** DRSTool onu kapatmayı önerir, kendi dosyalarını kaydetmesini bekler, yazar ve yeniden başlatmayı önerir. Bir Steam oyunu çalışırken bunu yapmaz.

**Profil–oyun bağlantısı.** Lutris, Steam, Heroic veya Bottles sekmesinden (ya da karttan) yapılan her yazma, hangi profilin hangi oyuna yazıldığını ve yazılanın parmak izini kaydeder. Bir profil kaydedildiğinde oyunları kontrol edilir: bazılarında eski sürüm varsa bir bildirim **Update N games…** önerir; bu, oyunları listeler (güncellenecekleri işaretleyin) ve kaydedilmiş profili her birine yazar. Aynı liste profilin sağ tık menüsünde de vardır (*Linked games…*) ve profil listesi her profili kaç oyunun kullandığını gösterir. Profil yeniden adlandırılınca bağlantılar korunur; silinince oyunların bağı kaldırılır (son yazma kaydı kalır). Steam oyunlarına yazmak için, Steam sekmesinde olduğu gibi Steam kapalı olmalıdır.

**Ne değişti?** Oyunlar sekmesinde "dün çalışıyordu" sorusunun sayfası: yeni NVIDIA sürücüsü ve bilinen sorunları, başka bir Proton / Wine sürümüyle çalışan oyunlar, DRSTool'un kurup başka bir şeyin değiştirdiği DLL'ler, profilinin gerisinde kalan oyunlar, eskimiş ayarlı profiller ve güncelleme denetiminin bulduğu yeni sürümler. Her satırda ne zaman fark edildiği ve düzelten ya da doğru yeri açan tek bir düğme vardır. *Gördüm* satırı kaldırır, *⋯* o türün tamamını gizler. İlk çalıştırma yalnızca başlangıç durumunu kaydeder. Karşılaştırma açılıştan ve kitaplık taramasından sonra arka planda yapılır; üst çubuktaki `Δ` düğmesi sayıyı gösterir.

**Tam yedek.** *Menü › Tam yedek…* veya `drstool --backup DOSYA`, DRSTool'da yaptığınız her şeyi tek zip dosyasına kaydeder: profiller, hangi oyunun hangi profili kullandığı, kişisel katalog, tarifler, `dxvk/` dosyaları, `flm.conf`, favoriler ve görünüm. Dışarıda kalanlar pencerede yazar (önbellekler, DLL yedekleri, oturumlar, taslak, `/etc/lutris-game-tune.conf`). Ev klasörünüzün yolları `~` olarak yazılır, oyunların dosya yolları alınmaz; böylece dosya başka bir bilgisayara uyar ve oyunlar orada *bağlı, henüz yazılmadı* görünür. Dosyada ortam değişkenlerinizdeki erişim anahtarları bulunabilir, bu yüzden yalnızca siz okuyabilirsiniz. Geri yüklerken neyin değişeceği gösterilir ve her bölüm için ekleme, değiştirme veya atlama seçilir; kitaplık ya da program yükleyen değişkenler önceden listelenir. Önceki durum `~/.local/state/drstool/full-backups/` altında saklanır. Bozuk dosya, hiçbir şey değişmeden reddedilir.

Aynı pencerede, git veya Syncthing için her profili ayrı dosya olarak tutan bir klasör seçebilirsiniz. DRSTool bu klasörü hiçbir yere göndermez. Oradaki bir dosya değişirse bir şerit, değişikliği almayı veya sizinkini korumayı önerir.

### Başlatıcılar ve senkronizasyon
Senkronizasyon sekmeleri geçerli yapılandırmayı oyunun başlatıldığı yere yazar. Her yazmada zaman damgalı yedek alınır.

| Sekme | Ne yapar |
|---|---|
| **Launch line** | Çalıştırılabilir `env … gamescope … -- <komut>` satırı. İsteğe bağlı **umu-launcher** modu komutu `umu-run <exe>` olarak sarar ve `PROTONPATH` (GE-Proton / UMU-Latest / kurulu bir Proton), `GAMEID`, `STORE` ve `WINEPREFIX` ekler. Kabuk betiği olarak kaydedilebilir. *Copy live line* bunun yerine `drstool --run PROFIL -- %command%` verir (bkz. Komut satırı) |
| **Lutris** | Bir oyunun YAML'ını okur ve yazar (`system.*` anahtarları, ortam değişkenleri, Gamescope seçenekleri, Lutris Game Tune komutları) ve geri alır ("Seçili oyundan yükle"). Yalnızca DRSTool'un yönettiği anahtarlar değişir; elle yazılmış anahtarlar korunur ve onay penceresi silinecek her şeyi listeler |
| **Steam** | Kurulu bir oyunun başlatma seçeneklerini `localconfig.vdf` içine yazar; isteğe bağlı olarak **oyun başına Proton sürümünü** de (`config.vdf` içindeki `CompatToolMapping`): GE-Proton, Proton-CachyOS ve resmi Valve sürümleri listelenir, "Steam default" override'ı kaldırır. Steam kapalı olmalıdır; yazmadan önce geri okuma kontrolü yapılır |
| **Heroic / Bottles** | Ortam değişkenlerini ve sarmalayıcıları başlatıcının kendi oyun yapılandırmasına yazar |
| **dxvk.conf** | `DXVK_CONFIG` anahtar seçicisini oyun klasöründe gerçek bir `dxvk.conf` dosyasına ya da `~/.config/drstool/dxvk/<ad>.conf` + `DXVK_CONFIG_FILE` olarak yazar. Elle yazılmış satırlar korunur, DRSTool'un anahtarları işaretli tek bir blokta durur, önce diff gösterilir. (vkd3d-proton'un yapılandırma dosyası yoktur; `VKD3D_CONFIG` ortam değişkeni olarak kalır.) |
| **Add to Steam** | Steam kütüphanesine Steam dışı oyun ekler (`shortcuts.vdf`): geçerli yapılandırma başlatma seçeneklerine yazılmış bir program ya da betik (Windows `.exe` için bir Proton sürümü önceden seçilir), Shortcut sekmesinde oluşturulmuş bir DRSTool başlatıcısı ya da kendi başlatıcısıyla açılan bir Lutris / Heroic oyunu. DRSTool'un eklediği kısayollar etiketlenir; sonradan düzenlenebilir ya da kaldırılabilir. Steam kapalı olmalıdır; dosya yazılmadan önce geri okunur ve `.bak` yedeği tutulur |
| **Shortcut** | Bağımsız bir başlatıcı betiği (`~/.local/share/drstool/launchers/`) ve `.desktop` girdisi oluşturur; isteğe bağlı lutris-game-tune ile (PRE → RUN → POST). Betik, oluşturulduğu andaki yapılandırmanın anlık görüntüsüdür |
| **History / Import .nip** | Bkz. Profiller |

### Ek Araçlar
**Derleme ve ayarlama**
- **vk_flip_meter**: FLM ayarlarını `flm.conf` dosyasına aktarma ve otomatik canlı yenileme
- **lutris-game-tune**: ayarlayıcı yapılandırmasını ve oyun bazlı Lutris ayarlarını düzenleme
- **DLL Manager** (eski DLSS Updater ve Prefix Doctor'ın yerine): sistemdeki oyunları bulur — Steam, Lutris, Heroic (Epic / GOG / Amazon / elle eklenen), Bottles ve sizin eklediğiniz klasörler — ve her oyun için içindeki DLSS SR / RR / FG ve Streamline sürümlerini, Wine prefix'indeki DXVK / vkd3d-proton / dxvk-nvapi sürümlerini gösterir. *Check for updates* NVIDIA NGX sunucularındaki tüm sürümleri (staged sürümler dahil, SHA-256 doğrulamalı) ve en yeni GitHub sürümlerini listeler; her bileşen için hedef sürümü seçin, oyunları işaretleyin (ya da *select games with updates*) ve *Update selected*'e basın. Yalnızca oyunda zaten bulunan dosyalar değiştirilir (Streamline bir bütün olarak güncellenir), sembolik bağlantıların içine asla yazılmaz, her dosya atomik olarak değiştirilir ve `~/.local/share/drstool/dll-backups/` altına yedeklenir; *Restore…* orijinalleri geri koyar (oyun o dosyayı bu arada kendisi güncellediyse dokunmaz). Proton prefix'leri Proton'a bırakılır; anti-cheat içeren oyunlar kendiliğinden seçilmez. *Download only…* seçilen DLSS / Streamline sürümlerini bir klasöre indirir. Üst sıradaki **⊞ Windows libraries…** seçili oyunun Wine prefix'ine winetricks'in *dlls* kategorisindeki **327 kütüphanenin tamamını** kurar (Steam/Proton oyunlarında protontricks ile): Visual C++, DirectX / D3DX, .NET, codec'ler …; aranabilir, kategorilere ayrılmış, prefix'te kurulu olanlar `winetricks.log`'dan işaretlenir, oyunların en çok istediği ★ önerilenler üstte durur, çalıştırılacak komut önizlenir. Aynı pencere Games kartındaki *Windows libraries…* düğmesinden de açılır; oyunun logu `MSVCP140.dll not found` gibi bir hata veriyorsa kartta doğru kütüphaneyi önceden seçili açan *Fix: install vcrun2022…* düğmesi çıkar. *Restore…* artık "eksik olanı da kur" ile prefix'e eklenen DLL'leri de siler
- **MangoHud** ve **vkBasalt**: kaplama / son işlem yapılandırması için seçenek üreticileri
- **Tool Manager** (Extra Tools › Build & install): Proton çatallarını (GE-Proton, Proton-CachyOS, Proton-Wineland, Proton-EM, dwproton, Proton-Tkg, Luxtorpeda, Boxtron, Roberta, Steam-Play-None, SteamTinkerLaunch), Wine yapılarını (Lutris-Wine, Kron4ek, Wine-Tkg), DXVK'yı (sürüm / Async / nightly) ve vkd3d'yi (proton / lutris) Steam'in `compatibilitytools.d` klasörüne, Lutris'e, Heroic'e, Bottles'a, umu klasörüne ya da seçtiğiniz herhangi bir klasöre indirir — [protondl](https://davidotek.github.io/protondl/) ile aynı katalog ve klasör düzeni; iki programdan biriyle kurulan araç diğerinde de tanınır. Proje sağlama toplamı yayımlıyorsa arşivler SHA-512 ile doğrulanır, önce bir hazırlık klasörüne açılır (başarısız ya da iptal edilen kurulum geride hiçbir şey bırakmaz); araçlar güncellenebilir (kurulu her ana sürüm kendi içinde; istenirse eski sürüm silinerek), kaldırılabilir veya Steam'in genel varsayılan Proton'u yapılabilir. Proton-CachyOS, CPU'nuzun desteklediği en iyi x86-64 seviyesini seçer. GitHub'ın saatte 60 istek sınırını aşmak için DRSTool'u başlatmadan önce `GITHUB_TOKEN` tanımlayın. *Oyunları taşı…* düğmesi, seçili sürümü kullanan tüm oyunları Steam, Lutris, Heroic ve Bottles'ta tek seferde kurulu başka bir sürüme geçirir: oyunları işaretleyin, farkı okuyun, tek tıkla geri alın. Ya bütün dosyalar değişir ya hiçbiri; Wine prefix'ine dokunulmaz

**Kontrol ve teşhis**
- **Linter**: birbiriyle çelişen ya da bu sistemde çalışamayacak kombinasyonları bulur (ör. WoW64 ile `PROTON_NVIDIA_LIBS`, NVIDIA'da FSR4, çift gecikme yığını); çoğu bulgunun tek tıkla düzeltmesi vardır
- **System**: NVIDIA sürücüsü, Vulkan aygıtları, ntsync, oturum türü ve kurulu araçlar; bir kez sorgulanır, Linter ve kullanılamayan öğelerin grileştirilmesiyle paylaşılır. Bağlı ekranları da listeler: etkin mod, yenileme hızı, VRR aralığı ve HDR, her biri kaynağıyla (`kscreen-doctor` üzerinden KDE masaüstü veya `/sys/class/drm` altındaki EDID). İkisinin de bildirmediği bilgi "bilinmiyor" olarak görünür. VRR aralığı ekranın kendi sınırıdır, VRR'ın açık olduğunu kanıtlamaz
- **Cache**: NVIDIA GL/compute, Mesa, DXVK ve vkd3d-proton önbelleklerinin boyutları (sürücü önbellekleri, her kütüphanedeki Steam `shadercache/<appid>`, Lutris oyun başı önbellekleri, Env Vars sekmesindeki yollar, eklediğiniz klasörler); aç / temizle işlemleri. NVIDIA sürücü sürümü değişince sürüme bağlı önbellekler geçersiz olarak işaretlenir
- **Upstream drift**: güncel DXVK, vkd3d-proton, dxvk-nvapi, gamescope kaynaklarını ve `NvApiDriverSettings.h` dosyasını indirip kataloğa karşı yeni / kaldırılmış env var, `dxvk.conf` anahtarı, `VKD3D_CONFIG` flag'i, gamescope CLI flag'i ve DRS ID'lerini listeler; satırlar "incelendi" olarak işaretlenebilir. "gone" işaretli env var satırları "yeni sürümde kaldırıldı, fork'lar veya eski sürümler için hâlâ geçerli" anlamına da gelebilir. *Katalog güncelle…*, DRSTool'u güncellemeden son DRSTool sürümünden daha yeni bir ayar kataloğu (açıklamalar, çeviriler, kurallar, tarifler) alır, neyi değiştirdiğini gösterir ve geri dönebilir. Yalnızca DRSTool imzası taşıyan paket kullanılır (`ssh-keygen` gerekir), bkz. [docs/CATALOG_SIGNING.md](docs/CATALOG_SIGNING.md)
- **Frametime**: MangoHud CSV logları ve `FLM_CSV` dökümleri: ortalama FPS, %1 / %0.1 low, yüzdelikler, stutter ve hitch sayıları ve frametime grafiği. İkinci bir koşuyu yükleyerek iki yapılandırmayı yan yana karşılaştırın (B, A'ya göre %)
  Grafiğin altındaki tek cümle kare hızını neyin sınırladığını söyler: GPU, bir FPS sınırlayıcı, VRAM baskısı veya tam kullanılmayan GPU. Dayandığı ölçümleri ve güven düzeyini gösterir, ilgili ayara bağlantı verir. Aynı cümle oyun kartında da görünür. Bunun için GPU yükü içeren bir MangoHud kaydı gerekir; FLM kayıtları ve sensörsüz kayıtlar *Belirsiz* sonucunu verir. Ortalama işlemci yükü tek çekirdek sınırını gizlediği için DRSTool hiçbir zaman "işlemci sınırı" demez. VRAM sonucu, kartın kapasitesi için `nvidia-smi` ister
- **Live process**: çalışan oyunu seçin; DRSTool'un ayarladığı ortamı sürecin gerçekten aldığı ortamla (`/proc/<pid>/environ`: ✔ eşleşiyor / ≠ farklı / ✗ eksik) karşılaştırır. Sürece yüklenmiş DXVK, vkd3d-proton, dxvk-nvapi, NGX / Streamline DLL'lerini ve Vulkan katmanlarını da listeler; DRS ayarı yapılmış ama NVAPI DLL'i yüklenmemişse uyarır
- **Oynat'tan sonra denetim**: ▶ Oynat ile başlatılan oyunun süreci en çok 3 dakika aranır, ortamı oyuna yazılan profille karşılaştırılır ve tek bir ileti gösterilir. Sonuç oyun kartında kalır; *Göster* düğmesi Canlı süreç sayfasını o süreç seçili olarak açar. Bulunamayan oyun için ayar eksik denmez, *doğrulanamadı* denir. Anti-cheat bulunan oyunlar siz izin vermedikçe okunmaz; iki seçenek de *Görünüm* penceresindedir
- **Logs**: Proton (`steam-<appid>.log`), DXVK ve vkd3d-proton log görüntüleyici: önem filtresi, arama ve takip modu. Yaygın hataları (NVAPI yok, nvcuda, GPU device lost, bellek yetersiz, ntsync, esync dosya tanımlayıcı sınırı, Vulkan aygıt/uzantı hataları, NGX, eksik DLL importu) ipucuyla ve güvenli olduğu yerde tek tıkla düzeltmeyle tanır. "Enable logging vars" `PROTON_LOG`, `PROTON_LOG_DIR` ve `DXVK_LOG_PATH` değerlerini ayarlar
- **Game hints**: listeden oyununuzu seçin (Steam, Lutris, Heroic, Bottles …; yazarak aranır) — Steam appid'si kendiliğinden bulunur (Steam dışı oyunlarda ada göre aranır, açık farkla kazanan alınır, belirsizse siz seçersiniz ve appid o oyun için hatırlanır), sonra ProtonDB sonucu, "ne denemeli" notları ve işaretleyip Environment sekmesine uygulayabileceğiniz ayarlar gelir. Listede olmayan oyun için kutuya appid ya da ad yazılır. Öneriler üç kaynaktan gelir ve her biri *Source* sütununda etiketlenir:
  1. *heuristic*: oyunun grafik API'sine dair basit kurallar (ör. NVIDIA'da Direct3D 11/12 için `PROTON_ENABLE_NVAPI=1`)
  2. *system*: bu makineden türetilir (ntsync aygıtı var, hibrit NVIDIA + iGPU → PRIME offload değişkenleri, Wayland oturumu)
  3. engine ve **ProtonDB tier** notları: Unreal / Unity / native Vulkan / D3D9 dönemi uyarıları ve hangi Proton sürümünün denenmesi gerektiği (gold/platinum için stok Proton, silver için Experimental veya GE-Proton, bronze/borked için GE-Proton / Proton-CachyOS ya da eski bir Valve sürümü, trending tier'dan regresyon veya iyileşme ipuçları ve kurulu sürümleriniz)

  Yalnızca DRSTool kataloğunda bulunan değişkenler önerilir, zaten ayarlı değerler atlanır ve sonuçlar bir hafta önbellekte tutulur.

  **Steam'de olmayan oyunlar** (Lutris, Heroic, Bottles, elle eklenenler): oyunun adını yazın ya da başlatıcılarınızdan seçin; *Find appid* Steam mağazasında arar ve benzerlik puanıyla eşleşmeleri listeler. *Use selected appid* aramayı çalıştırır; *Use + set as umu GAMEID* ayrıca Launch line sekmesindeki `GAMEID` alanını `umu-<appid>` ile doldurur. Steam'de satılmayan oyunun eşleşmesi çıkmaz (`umu-0` kullanın).
- **Community tips ⚠**: ProtonDB *kullanıcı raporlarında* geçen ortam ayarları; bilerek ayrı bir sekmede tutulur. Yalnızca bir raporda geçse bile her bahis listelenir ve yanında raporlayanın GPU'su ve sürücüsü, Proton sürümü, işletim sistemi ve kernel'i, değerlendirmesi ve rapor tarihi gösterilir (CPU ve RAM için satırın üzerine gelin). Filtreler: yalnızca NVIDIA raporları, son 6 / 12 ay ve "yalnızca DRSTool'un ayarlayabildiği değişkenler"; *Seen* sütunu aynı ayarın kaç raporda geçtiğini gösterir. Veri, ProtonDB'nin herkese açık aylık rapor dökümünden gelir (github.com/bdefore/protondb-data, ODbL): *Download / update ProtonDB report data* düğmesine bir kez basın (~70 MB, birkaç saniyede yerel olarak indekslenir, son 12 ay tutulur); sonrasında her oyun çevrimdışı aranır. Denemeden önce raporlayanın kurulumunu kendinizinkiyle karşılaştırın. **Riski size aittir**: bunlar bireysel deneyimlerdir, DRSTool doğrulamamıştır; farklı donanım, sürücü, kernel, Proton sürümü ve Linux kurulumlarında farklı davranabilir, çökmeye veya performans kaybına yol açabilir. Hiçbiri önceden seçilmez, onay kutusunu işaretlemeden Apply düğmesi pasif kalır ve onay penceresi uyarıyı tekrarlar. DRSTool kataloğunda olmayan değişkenler yalnızca bilgi amaçlı gösterilir

### Komut satırı

Seçenek verilmezse `drstool` GUI'yi başlatır. Aşağıdaki seçenekler başsız (offscreen Qt, GUI ile aynı kod) çalışır, stdout'a yazar ve çıkar; profil adları büyük/küçük harfe bakmadan ve benzersiz alt dizgiyle eşleşir.

| Komut | Ne yapar |
|---|---|
| `drstool --list-profiles` | profil başına bir satır: DRS / env sayısı, GPU arch, gamescope |
| `drstool --print-env PROFIL [--format steam\|shell\|export\|json]` | launch line (`steam`: `env … -- %command%`, `shell`: `… "$@"`), `export` satırları veya tüm payload JSON olarak |
| `drstool --lint PROFIL [--strict]` | bu makinede tutarlılık linter'ı; hata varsa çıkış kodu 1 (`--strict` ile uyarıda da) |
| `drstool --apply PROFIL --lutris OYUN [--lutris-dir DIZIN] [--dry-run] [-y]` | profili Lutris sekmesiyle aynı şekilde bir Lutris oyun YAML'ına işler (önce yedek, elle yazılan anahtarlar korunur). `--dry-run` farkı yazdırır; `-y` yoksa sorar, terminal yoksa reddeder |
| `drstool --import-nip DOSYA [--nip-profile AD] [--into PROFIL \| --save-as AD]` | Profile Inspector `.nip` dosyasını `DXVK_NVAPI_DRS_SETTINGS`'e çevirir; isteğe bağlı olarak kayıtlı bir profile birleştirir veya yeni profil olarak saklar |
| `drstool --share PROFIL` | profilin paylaşım kodunu (`DRSTOOL1:…`) yazdırır |
| `drstool --import-share KOD\|- [--save-as AD] [--include-flagged]` | paylaşım kodunu çözer (`-` stdin'den okur), içeriğini ve bu makine için lint sonucunu yazdırır; `--save-as` kaydeder |
| `drstool --run PROFIL -- KOMUT [ARG…]` | KOMUT'u kayıtlı profil uygulanmış olarak çalıştırır: ortam değişkenleri ve önüne gamescope / MangoHud sarmalayıcısı. Profil her başlatmada okunur; bir kez ayarlayın (Steam launch options: `drstool --run AD -- %command%`; Lutris: komut öneki `drstool --run AD --`), DRSTool'da kaydedilen sonraki değişiklikler yeniden senkronlamadan bir sonraki açılışta geçerli olur — Steam için bu, Steam'i kapatmaya gerek kalmaması demektir. `--run` ilk seçenek olmalıdır; başlatıcının `PATH`'inde `drstool` bulunmalıdır. Profil yoksa komut başlatılmaz (çıkış kodu 2) |
| `drstool --run @game [--game-key ANAHTAR] [--strict] -- KOMUT` | aynısı, ama *başlatılan oyuna bağlı profille*: tek satır her oyuna uyar ve profil adı değişince bozulmaz. Oyun sırayla `--game-key`, `SteamAppId` ve `HEROIC_APP_NAME` ile bulunur; Lutris için anahtar gerekir (`lutris:<yapılandırma dosyasının adı>`). Steam / Heroic / Lutris eşitleme sayfasında (veya Steam’e ekle sayfasında) **Canlı satır** kutusunu işaretleyin; DRSTool satırı kendisi yazar ve daha önce yazdığı ayarları kaldırır. Bağlı profil yoksa oyun ayarsız başlar ve bildirim gösterilir; `--strict` verilirse başlamaz. Flatpak / Snap başlatıcılarında kullanılamaz |
| `drstool --run @game --guard -- KOMUT` | **güvenli başlatma**: DRSTool arka planda kalır ve oyunun nasıl kapandığını kaydeder. Aynı ayarlar oyunu ilk 60 saniyede art arda iki kez çökertirse sonraki başlatma son çalışan ayarları (en az 5 dakika sürüp normal biten oturum) kullanır; böyle bir kopya yoksa oyun ayarsız başlar. Bir bildirim bunu söyler; oyun kartı farkı, Kilitlenme laboratuvarı düğmesini ve *Profili yeniden dene* düğmesini gösterir. Profili değiştirmek sayacı sıfırlar. `DRSTOOL_NO_GUARD=1` tek başlatma için atlar. Kopya yalnızca sizin okuyabileceğiniz izinle `~/.local/state/drstool/known-good/` altındadır. **Canlı satır** kutusunun altında da seçilebilir. Sınır: Proton bazı oyunlarda çökmeyi 0 koduyla bitirir; bunlar fark edilmez |
| `drstool --profile PROFIL` | GUI'yi o profil yüklü açar |

Çıkış kodu: 0 tamam, 1 lint hatası / yazma başarısız, 2 hatalı argüman veya bulunamadı.

Tek çalıştırma için bir ortam değişkeni denemek üzere
`drstool --run "Oyun Profilim" --env DXVK_HUD=fps -- /oyun/baslaticisi` komutunu kullanın.
`--` öncesindeki her `--env AD=DEĞER` seçeneği o çalıştırmada profil değerinin üzerine yazılır.
Birden fazla değişken için seçeneği tekrarlayın. Aynı ad için son değer kullanılır, `AD=`
boş bir değer aktarır. Kayıtlı profil değerleriyle başlatmak için `--env` seçeneğini kaldırın.

`drstool --run "Oyunum" --with "HDR" -- KOMUT`, o çalıştırma için ikinci bir kayıtlı profili
ilkinin üzerine koyar: ikinci profilin ayarladığı değerler ilkinin yerine geçer, diğerleri aynı kalır.
Daha fazla katman için `--with` seçeneğini tekrarlayın. `DXVK_CONFIG` ve `VKD3D_CONFIG` bütün olarak değişir.

#### Bakım ve güvenlik raporları

Bunlar JSON yazdırır. Yalnızca `--restore-preview --apply`, `--archive-health --remove`,
`--trial-end`, `--trial-run` ve `--modernize --apply` dosya değiştirir.

| Komut | Ne yapar |
|---|---|
| `drstool --restore-preview YEDEK_DIZINI [--journal AD] [--folder DIZIN]` | DLL yedeği için geri yükleme provası (`manifest.json` ya da prefix yedeklerinde `prefix-*.json`): her dosyada mevcut durum, yedek, hedef ve yapılacak işlem (`restore`, `remove-added`, `already-original`, `conflict`, `missing-backup`, …). Geri yüklemek için önizlemenin belirteciyle `--apply --expect BELİRTEÇ` ekleyin; önizlemeden sonra bir dosya değiştiyse hiçbir şey yazılmaz. Çakışmalar `--include-conflicts` verilmedikçe atlanır (değişen dosya önce kenara kopyalanır) |
| `drstool --prefix-map [--prefix DIZIN]` | aynı gerçek Wine prefix'ini paylaşan oyunlar (Lutris, Bottles, Heroic, özel klasörler …). Winetricks penceresi de prefix paylaşılıyorsa uyarır |
| `drstool --record PROFIL --session-folder -- KOMUT` | başlatmanın zaten açtığı günlükler (FLM CSV/log, Proton, DXVK, vkd3d, dxvk-nvapi, MangoHud `output_folder` …) o oturuma ait bir klasöre yazılır; yeni bir şey açılmaz. `drstool --session-files KİMLİK [--open]` listeler veya açar |
| `drstool --apply PROFIL --lutris/--heroic/--bottles/--steam X --trial -y` | yalnızca sonraki başlatma için yazar: başlatıcı dosyası saklanır, `drstool --trial-run KİMLİK [--keep] -- KOMUT` oyunu başlatır ve sonra özgün dosyayı geri koyar (`--keep` ile denemeyi kalıcı yapar). Arada başka bir şeyin değiştirdiği dosyaya dokunulmaz (`conflict`). `drstool --trials`, `drstool --trial-end KİMLİK [--keep]` |
| `drstool --migrate-runner ESKİ YENİ [--dry-run] [-y]` | bütün oyunları bir Proton / Wine sürümünden diğerine, yeni sürümün kurulu olduğu her başlatıcıda taşır. `--migrate-runner --undo` son taşımanın dosyalarını geri koyar. Steam kapalı olmalıdır; prefix'e dokunulmaz |
| `drstool --tool-usage ARAÇ_DIZINI [--alternative AD]` | bir Proton / Wine sürümünü kullanan oyunlar ve ona işaret eden profiller; başka sürüme geçişin hiçbir şey yazmayan önizlemesi. Araç Yöneticisi'nde sürüm silinirken de bu oyunlar listelenir |
| `drstool --archive-health [--verify] [--remove DIZIN…]` | kaydedilmiş her çevrimdışı arşivi ayrı ayrı denetler (meta veri türleri, boyut, `--verify` ile SHA-512, yayıncı doğrulaması, son kurulum tarihi); yalnızca adını verdiğiniz klasörleri siler |
| `drstool --explain-setting AD [--profile P] [--env AD=DEĞER]` | bir değişkenin neye ihtiyaç duyduğu (katman, anahtar, sürüm notu), onu neyin geçersiz kıldığı ve bu değerlerle beklenen etki: `active`, `inactive`, `overridden`, `unknown` veya `not-set` |
| `drstool --storage-budget [--game-key ANAHTAR]` | oyun başına DLL / prefix yedekleri, oturum klasörleri, kayıtlar ve Proton günlüklerinin kullandığı alan ile kaydedilmiş arşivler ve temizlenebilir miktar. En eski ve en yeni sağlam yedek ile yarım kalmış işlemler hiçbir zaman temizlenebilir sayılmaz |
| `drstool --driver-check [PROFİL] [--driver-version X]` | kurulu NVIDIA sürücü sürümünün profiller için anlamı: sürücünün henüz okumadığı değişkenler ve sonraki bir sürümün düzelttiği bilinen sorunlar, düzelten sürümle birlikte (NVIDIA sürüm notlarından). Linter aynı notları kullanımdaki ayarlar için gösterir |
| `drstool --modernize [PROFİL] [--apply]` | güncel DXVK, vkd3d-proton ve Proton sürümlerinin artık okumadığı ayarlar ve yerlerine geçenler (ör. `DXVK_FRAME_RATE` → `dxvk.maxFrameRate`). Profilde seçili bir çatalın hâlâ okuduğu ayarlara dokunulmaz. `--apply` olmadan hiçbir şey yazılmaz; linter aynı adımları tek tıkla düzeltme olarak sunar |
| `drstool --whats-new` | son katalog güncellemesinin eklediği ve değiştirdiği öğeler. Environment sekmesindeki *New* çipi yeni değişkenleri listeler |
| `drstool --backup DOSYA` | profilleri, oyun bağlarını, kataloğu, tarifleri ve ayarları tek dosyaya kaydeder; var olan dosya yalnızca böyle bir yedekse değiştirilir |
| `drstool --restore-backup DOSYA [--dry-run] [-y] [--mode merge\|replace] [--part AD=KİP]… [--drop-flagged]` | geri yükler. `merge` (varsayılan) eksikleri ekler. Bölümler: `profiles`, `links`, `catalog`, `recipes`, `dxvk`, `flm`, `favorites`, `appearance`; bir bölümün kipi `skip` de olabilir |
| `drstool --catalog-status` / `--catalog-update [--dry-run]` / `--catalog-rollback` | hangi ayar kataloğunun kullanıldığı; en yeni imzalı kataloğu kur (sonraki açılışta geçerli olur); geri kaldır. `DRSTOOL_BUILTIN_CATALOG=1` kurulu katalogları yok sayar |

### Lutris notları
Lutris de kendi yapılandırmasına yazar; bir oyunu iki yerde de düzenlerseniz yukarıdaki dış değişiklik şeridini ve *Seçili oyundan yükle* düğmesini kullanarak DRSTool'u yeniden eşitleyin.

### Ağ erişimi
DRSTool'un çoğu çevrimdışı çalışır. Şu özellikler yalnızca düğmelerine bastığınızda internete bağlanır: **Upstream drift** (GitHub raw dosyaları; *Katalog güncelle* GitHub sürümlerine bakar), **DLL Manager** › *Check for updates* / *Update* (NVIDIA NGX sunucuları ve GitHub sürümleri), **Tool Manager** (GitHub / GitLab / Codeberg sürümleri ve araç arşivleri), oyun kartında **OptiScaler…** › *Oyun klasörüne kurulum…* (GitHub'daki OptiScaler sürümleri), **Game hints** (ProtonDB özeti ve PCGamingWiki), **Games** kartındaki *Fetch* (ProtonDB özeti), **Community tips** (GitHub raw üzerinden ProtonDB rapor dökümü, ~70 MB, yalnızca indirme düğmesine bastığınızda).

Kendiliğinden çalışabilen tek denetim vardır, o da siz açarsanız: *Menü › Görünüm › Yeni sürümleri denetle* (varsayılan: hiçbir zaman; haftada bir ya da yalnızca menüden seçilebilir). Burada kurulu bileşenlerin (DRSTool, Tool Manager sürümleri, DLSS / Streamline dosyaları, Wine prefix'lerindeki DXVK, vkd3d-proton ve dxvk-nvapi) en yeni sürümünü GitHub, GitLab, Codeberg ve NVIDIA NGX sunucusuna sorar. Sizinle ilgili bilgi göndermez, hiçbir şey indirmez, her yeni sürümü bir kez bildirir; istenen sürüm atlanabilir.

### DRSTool dosyalarını nerede tutar
| Yol | İçerik |
|---|---|
| `~/.config/drstool/profiles.json`, `history/` | profiller ve anlık görüntüleri; `profiles.json` bir biçim numarası taşır (`"$drstool": {"schema": 2}`). Daha yeni bir DRSTool'un yazdığı dosya salt okunur açılır, `profiles.v1.json` ilk yükseltmeden önce alınan kopyadır |
| `~/.config/drstool/game_links.json` | hangi profilin hangi oyuna yazıldığı (Games sekmesi) |
| `~/.config/drstool/dxvk/` | "config dir" modunda oluşturulan `dxvk.conf` dosyaları |
| `~/.local/share/drstool/launchers/` | Shortcut sekmesinin betikleri (`.desktop` dosyaları `~/.local/share/applications/drstool-*.desktop` altına gider) |
| `~/.local/state/drstool/draft.json` | kaydedilene veya bırakılana kadar kaydedilmemiş düzenlemeler |
| `~/.local/state/drstool/updates.json` | son güncelleme denetimi, bildirilen ve atlanan sürümler |
| `~/.local/state/drstool/last_seen.json` | *Ne değişti?* sayfasının karşılaştırdığı durum |
| `~/.local/state/drstool/full-backups/` | her geri yüklemeden önceki durum |
| `~/.local/state/drstool/mirror.json` | profil klasörüne en son yazılanlar |
| `~/.local/state/drstool/runner-migrations/` | *Oyunları taşı* işleminden önceki başlatıcı dosyaları (son 20) |
| `~/.cache/drstool/hints/`, `~/.cache/drstool/logs/` | Game hints önbelleği; "Enable logging vars" ile yazılan loglar |
| `~/.local/share/drstool/dll-backups/` | DLL Manager'ın değiştirdiği DLL'lerin orijinalleri (oyun başına son 10) |
| `~/.local/share/drstool/catalog/` | kurulu katalog güncellemeleri (son 3); yerleşik kataloğa dönmek için klasörü silin |
| `~/.local/state/drstool/optiscaler/`, `~/.local/share/drstool/optiscaler/` | hangi oyuna hangi OptiScaler dosyalarının eklendiği; sonraki kurulum için saklanan ayarlar |
| `~/.cache/drstool/optiscaler/` | son indirilen OptiScaler sürümü |
| `~/.cache/drstool/dll-manager/` | indirilen DLSS / Streamline sürümleri |
| düzenlenen dosyaların yanı | zaman damgalı `.bak` kopyaları |

(`XDG_CONFIG_HOME`, `XDG_DATA_HOME`, `XDG_STATE_HOME` ve `XDG_CACHE_HOME` dikkate alınır.)

## Gereksinimler

- NVIDIA GPU ve tescilli sürücü (DRS ayarları için)
- Python 3.12+
- PySide6
- İsteğe bağlı, belirli özellikler için: `bsdtar` (libarchive) veya 7-Zip (OptiScaler dosyaları), Lutris, Gamescope, Proton/Wine, FLM'yi derlemek için Vulkan SDK + CMake

## Hızlı kurulum (her dağıtım)

```bash
./install.sh      # etkileşimli; normal kullanıcınızla çalıştırın
./uninstall.sh    # geri kaldırır (profilleriniz ve DLL yedekleriniz siz istemedikçe kalır)
```

Kurulum betiği nereye kurulacağını (yalnızca siz için `~/.local` ya da tüm kullanıcılar için `/usr/local`), PySide6 / PyYAML eksikse nasıl kurulacağını (dağıtım paketleri ya da pip ile özel bir Python ortamı), vk_flip_meter'in derlenip lutris-game-tune'un (setuid ya da polkit) kurulup kurulmayacağını sorar. Bir şey değiştirmeden önce özet gösterir, `sudo`'yu yalnızca root gereken adımlarda kullanır, onay verirseniz eksik derleme araçlarını apt / dnf / pacman / zypper ile kurar ve güncellemek için yeniden çalıştırılabilir. Soru sormadan kurulum için seçenekler: `./install.sh --help` (`--yes --user --no-flm …`). Sistem diliniz Türkçeyse mesajlar Türkçedir.

## Kaynak koddan çalıştırma

```bash
pip install PySide6 pyyaml
python3 DRSTool.py
```

`drstool_gui/` ve `drstool_core/` klasörlerini `DRSTool.py`'nin yanında tutun — arayüz paketi ve katalog verisi orada durur.

## AppImage

Python ve Qt'yi içinde taşıyan tek dosya; x86-64 ve glibc 2.35 veya yenisi için (Ubuntu 22.04 ve sonrası). Her sürümde `SHA256SUMS` ile birlikte yayımlanır:

```bash
chmod +x DRSTool-*-x86_64.AppImage && ./DRSTool-*-x86_64.AppImage
```

DRSTool'un yazdığı başlatma satırları AppImage dosyasının kendi yolunu kullanır; bu yüzden dosyayı sabit bir yerde tutun ve `.AppImage` uzantısını koruyun. Taşırsanız oyun kartı, oyunun artık orada olmayan bir dosyayı başlattığını söyler; *Oyuna yaz* bunu düzeltir. AppImage'ın ortamından hiçbir şey oyunlara, Steam'e, `pkexec` veya `nvidia-smi` komutlarına geçmez. vk_flip_meter ve lutris-game-tune yine *Ek Araçlar* sayfasından ayrıca derlenip kurulur; root bağlanan imajı okuyamadığı için kaynakları önce `~/.cache/drstool/appimage/` altına kopyalanır. `zstd`, `cmake`, `notify-send` gibi araçlar sisteminizden kullanılır.

Kendiniz üretmek için: `python -m build --wheel`, ardından Ubuntu 22.04'ten yeni olmayan bir sistemde (ya da `ci.yml` dosyasındaki gibi onun kapsayıcısında) `scripts/build-appimage.sh dist/drstool-*.whl`. `scripts/appimage-smoke.sh DOSYA` sonucu denetler.

## pip / pipx ile kurulum

```bash
pipx install git+https://github.com/arabcian/DRSTool   # ya da: pip install --user .
drstool
```

vk_flip_meter ve lutris-game-tune kaynakları `<prefix>/share/drstool/` altına kurulur; arayüz onları yine derleyip kurabilir.

## Dağıtım paketleri

Release'lerde aşağıdaki dağıtımların her biri için paket bulunur; her paket yayınlanmadan önce temiz bir container'a kurulup açılır. Dosyayı [releases sayfasından](https://github.com/arabcian/DRSTool/releases) indirip çalıştırın:

| Dağıtım | Kurulum |
| --- | --- |
| Debian 13, Ubuntu 26.04 | `sudo apt install ./drstool_*_amd64.deb` |
| Fedora 44 / 45 | `sudo dnf install ./drstool-*.fc44.x86_64.rpm` (veya `fc45`) |
| openSUSE Tumbleweed | `sudo zypper install --allow-unsigned-rpm ./drstool-*.opensuse.tumbleweed.x86_64.rpm` |
| Arch Linux ve türevleri | `sudo pacman -U ./drstool-*-x86_64.pkg.tar.zst` |

Paketler imzalı değildir. Aşağıdaki Arch `drstool-git` paketiyle aynı parçaları içerir; lutris-game-tune arayüzden kurulur. Debian 12 ve Ubuntu 24.04 PySide6 sunmaz: orada AppImage kullanın.

## Arch Linux'a kurulum

```bash
cd packaging/arch && makepkg -si
```

Arayüzü, vk_flip_meter katmanını, masaüstü girdisini ve simgeyi kurar. lutris-game-tune `/usr/local` altında durduğu için arayüzden kurulur (Extra Tools › lutris-game-tune).

## Testler

```bash
python3 -m unittest discover -s tests -p 'test_core.py' -v     # drstool_core, Qt gerekmez
QT_QPA_PLATFORM=offscreen python3 -m unittest tests.test_gui -v  # arayüz uçtan uca, sahte ev klasörüyle
bash lutris-game-tune-main/tests/run-tests.sh                   # lutris-game-tune (normal kullanıcı olarak)
scripts/test-flm-runtime.sh                                     # FLM, gerçek Vulkan yükleyicisiyle (lavapipe, vkcube, Xvfb)
```

`tests/test_properties_*.py` için `pip install hypothesis` gerekir, yoksa atlanırlar. `DRSTOOL_HYPOTHESIS=deep` onları çok daha fazla örnekle çalıştırır.

### Sürümler

`drstool --version` ve *Menü*'nün en altı sürümü gösterir (git kopyasında commit de görünür). Yayımlamak için: `drstool_core/version.py` içinde `VERSION` değerini yaz, `CHANGELOG.md` dosyasına kaydını ekle ve `v<sürüm>` etiketini gönder. Üçü farklıysa yayın durur; aynıysa bütün CI çalışır, ardından wheel, kaynak paketi, AppImage ve `SHA256SUMS` yayımlanır.

## Gentoo'ya kurulum

Dahil olan ebuild (`drstool-9999.ebuild`) git'ten çeken bir live ebuild'dir.

USE bayrakları:

| Bayrak | Varsayılan | Etkisi |
|---|---|---|
| `flip-meter` | açık | vk_flip_meter Vulkan katmanını (C++) derler ve kurar |
| `lto` | kapalı | Katmanı `-flto` ile derler (`flip-meter` gerektirir) |
| `pgo` | kapalı | Katman için iki geçişli profil tabanlı optimizasyon (`flip-meter` gerektirir) |
| `lutris-tune` | açık | lutris-game-tune sarmalayıcısını, betiğini ve varsayılan yapılandırmayı kurar |
| `polkit` | kapalı | lutris-game-tune sarmalayıcısını **setuid olmadan** kurar: PRE/POST `pkexec` (polkit kuralı) ile, RUN yalnızca `cap_sys_nice` dosya yetkisiyle çalışır |

```bash
emerge --oneshot games-util/drstool
```

Not: lutris-game-tune yetkili bir sarmalayıcı gerektirir — varsayılan olarak setuid root, ya da `USE=polkit` ile pkexec + dosya yetkisi. Ebuild bunu ayarlar; `lutris-game-tune-wrapper STATUS` ile (polkit kipinde `pkexec` üzerinden) kontrol edebilirsiniz.

## Kullanım notları

- Değişiklikler seçili oyunun yapılandırmasına uygulanır. Yazmadan önce önizlemeyi kontrol edin.
- Ayarlar diske yazılır ve bir sonraki oyun başlatmada etkili olur. lutris-game-tune değişiklikleri bir sonraki PRE çalıştırmasında uygulanır.
- Lutris YAML dosyasını yedekleyin. Bir Lutris yapılandırmasına yazmadan önce DRSTool, yanına zaman damgalı bir `.bak` kopyası oluşturur ve en son 5 tanesini tutar.

## Proje yapısı

```
DRSTool.py                 giriş betiği (drstool_gui.app.main'i başlatır)
drstool_gui/               PySide6 arayüzü, her sayfa / özellik için bir modül (aşağıya bakın)
install.sh / uninstall.sh  her dağıtım için etkileşimli kurulum
drstool_core/              Qt'siz kod: katalog (modeller, yükleyici, data/*.json), paylaşım kodu, Steam kısayolları, oyun / DLL tarama, DLL değiştirme, oyun bilgisi ve profil–oyun bağlantıları
tests/                     birim testleri (core) ve ekransız arayüz testleri
assets/drstool.png         uygulama simgesi
assets/drstool-256.png     aynı simgenin açılışta yüklenen, pencere boyutundaki kopyası
assets/drstool.svg         simgenin kaynağı
data/drstool.desktop       masaüstü girdisi (pip / Arch)
drstool-9999.ebuild        Gentoo ebuild
packaging/arch/PKGBUILD    Arch Linux paketi (drstool-git)
pyproject.toml             pip / pipx kurulumu
CHANGELOG.md               sürüm başına değişiklikler
vk-flip-meter-main/        FLM Vulkan katmanı (C++, CMake)
lutris-game-tune-main/     Lutris ayarlayıcı (Bash + C sarmalayıcı: setuid ya da polkit)
DISCLAIMER.md              risk bildirimi
LICENSE                    MIT
```

### Katalog verisi

DRS ayarları, GPU mimarileri, ortam değişkenleri, Gamescope bayrakları, `dxvk.conf` anahtarları ve `VKD3D_CONFIG` bayrakları kod değil veridir: `drstool_core/data/*.json` (veri sınıfları `drstool_core/models.py`, yükleyici `drstool_core/catalog.py`). Yeni bir değişken ya da DRS ayarı eklemek bir JSON girdisi eklemektir; varsayılana eşit alanlar (boş açıklama, seçeneksiz …) yazılmayabilir. `tests/test_core.py` içindeki `CatalogTests` yinelenen girdileri ve seçeneksiz `enum`'ları yakalar.

### Arayüz paketinin yapısı

`drstool_gui/` her sayfa ya da özellik için bir modül içerir ve modüller yalnızca aşağıya doğru import eder: en altta `base`, `theme`, `widgets`; sonra uygulamanın bildikleri (`catalog_data`, `lookup`, `sysinfo`, `state`, `lint`, `launch_import`); sonra sayfalar (`settings_manager`, `setting_editor`, `env_widgets`, `profiles`, `launchers`, Extra Tools sayfaları …); en üstte `main_window`, `cli` ve `app`. Her modül, ne içerdiğini söyleyen bir docstring ile başlar. Üst düzey import'un döngü oluşturacağı birkaç fonksiyon (`lookup.env_def`, `state._gs_flag_name`, `launch_import.parse_launch_text` / `op_label`, `steam_utils.steam_compat_tools` / `steam_install_dirs`) bir sayfa sınıfını fonksiyonun içinde import eder.

### Oyun oturumlarını kaydetme ve performans geçmişi

Oyunu ön planda çalıştırarak bir oturum kaydetmek için `drstool --record PROFILE -- COMMAND` komutunu kullanın. Steam başlatma seçeneklerinde aynı işlem için `drstool --run PROFILE --record -- %command%` yazın. Son oturumları `drstool --sessions` ile listeleyin. Etiketli ölçümleri `drstool --perf-report steam:APPID` komutuyla veya **Oyunlar** kartındaki karşılaştırma düğmesiyle inceleyin. Canlı süreç denetimi, düzenleyicideki veya profildeki etkin değişkenlerin ve sürecin aldığı ortamın kaynağını gösterir. Kayıt için `--record` seçeneği gerekir.

`--` işaretinden önce `--telemetry` eklerseniz GPU sıcaklığı, gücü, saat hızları, yükü, VRAM ve saat hızını düşüren nedenler NVIDIA sürücüsünün NVML kütüphanesiyle saniyede bir kaydedilir. Değerler oturum kaydının yanındaki `<oturum kimliği>.telemetry.csv` dosyasına, özetleri de kaydın kendisine yazılır. Okuma ayrı bir süreçte yapılır; kütüphane yoksa veya hata verirse oyun etkilenmez. *Çekirdek olayları…* bir Xid anının çevresindeki 30 saniyeyi gösterir. `drstool --game-report ANAHTAR --include-telemetry` CSV dosyasını tanı paketine ekler.

## Lisans

MIT. Ayrıntılar için [LICENSE](LICENSE).

## Sorumluluk reddi

Bu proje yapay zekâ desteğiyle geliştirilmiştir ve garanti verilmeden sunulmaktadır. Tam metin için [Sorumluluk reddi](DISCLAIMER.tr.md) dosyasına bakın.

## Oyun tanı raporları ve kurtarma envanteri (2026.11.19.3)

Kayıtlı oyun oturumlarına yakın NVIDIA Xid/AER/OOM olaylarını görmek için `drstool --kernel-events steam:1091500`, daha önce kaydedilmiş yedekleri salt okunur listelemek için `drstool --recovery-list`, oyun bazlı yerel tanı ZIP'i oluşturmak için `drstool --game-report steam:1091500 --out ~/game-report.zip` kullanılabilir. Kernel olaylarının yakın zamanda görünmesi tek başına nedensellik kanıtı değildir. `--include-kernel` ve `--log` isteğe bağlıdır; raporu başkalarıyla paylaşmadan önce inceleyin.

Arayüzde **Oyunlar → Kayıtlı oturumlar** bölümünden çekirdek olaylarını inceleyebilir ve tanılama raporu dışa aktarabilirsiniz. Yedek envanterini **Ek Araçlar → Kurtarma Merkezi** bölümünde görebilirsiniz.

### Çökme Laboratuvarının Bayesçi modeli

Model, olası çökme nedenlerini gözlemlere göre değerlendirir. Planlayıcı, deneme süresini hesaba katarak sonraki testi önerir. Doğrulama kuralları ve oturum biçimi güncellenmiştir.
