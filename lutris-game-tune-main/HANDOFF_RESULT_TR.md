# Lutris Game Tune — devir uygulama sonuçları

20 Aralık 2026 · Taban: `0abccb8bb59c24c170a6a4676b283e04fdba666b`.

## Hata düzeltmeleri

| Madde | Uygulama | Doğrulama / sınır |
|---|---|---|
| H01–H02 | Eski oturumu ayrı alt kabukta geri al; özetten bağımsız .session/.applying kayıtları ve atomik durum dosyaları. | İki eski oturum varyantı, özet I/O hatası, normal PRE/POST. |
| H03 | sched_ext çocuğu FD 9'u kapatır ve kimlik kaydı oluşmadan scheduler çalıştırmaz. | Sahte uzun ömürlü scheduler ile kilit yeniden alınabildi. |
| H04, H16 | PCI, GPU UUID ve Wi-Fi kimliği kaydı değişiklikten önce; başarısız girdiler tutulur; X3D zaman aşımı, VM çiftlerinin tek atomik yedeği. | Kısmi PCI dönüşü, başarısız kayıt, bağımsız aygıt hata kayıtları, VM çiftinin tekrar denenmesi. Eski sürüm kayıtları donanım kimliği bilgisi içermeyebilir. Gerçek donanım testi gerekli. |
| H05–H07 | cpuset ve PID başlangıç zamanı/orijinal grup kimliği; geçersiz bölümde geri alma, bilinmeyen gruba süreç taşımama. | İki aşama hata enjeksiyonu, yeniden oluşturulan cgroup korunması, özgün yolun kaydı. Canlı cgroup v2 ve sistemd/elogind gerekli. |
| H08–H10 | NUMA CPU aralıkları ve izinli bellek düğümleri, THP mod izin listesi, WARN eşiği. | Simülasyonlar geçti. |
| H11–H13 | Supervisör/token önerisi, belirsiz eski PRE reddi; CCD opt-in; GUI yalnızca değişen anahtarları yazar, disk sürümünü kontrol eder. | Token reddi, varsayılan, dokuz gizli anahtar ve gelecekteki bilinmeyen değer korunması. |
| H14–H15 | Linux subreaper ile ayrılan alt süreçler beklenir; CCD tarama arka planda, PRE kilidiyle yaşamaz. | setsid senaryosu ve başlangıç beklemesi kontrolü. Kalıcı yardımcı süreçler güvenli varsayılan gereği POST'u geciktirebilir; oyun ile kalıcı yardımcıyı otomatik ayırmak çözülmedi. |
| H17 | Eksik profil için DRYRUN hata döndürür; log rotasyonu ve yazımı olmaz, sonuç donanım yazımının garantisi değildir. | Eksik profil reddedildi. |
| H18 | Manuel kaldırma aktif/belirsiz oturum veya kalan kayıt varsa durur; kaldırma kilidi ve PRE kapısı. Gentoo prerm denetimi. | Geçici durum dizini üzerinde aktif/kaldırılabilir senaryo. Gerçek Portage unmerge/upgrade çalıştırılmadı. |
| H19–H20 | PID ile starttime birlikte kaydedilir; yeniden kullanılan PID'ye eski kayıt uygulanmaz; canlı test sayısal starttime kullanır. | Sahte yeniden kullanılan PID ve canlı süreç testi. Linux cgroup yazma arayüzü PID tabanlı olduğundan son kullanıcı-çekirdek yarışı bütünüyle kaldırılmış değildir. |
| H21–H22 | Ortak kurulum önkoşulu; bilinmeyen mod/eksik dosya/pkexec durumunda bozuk önek kaydetme engeli; THP belge/örnek/varsayılan tutarlılığı. | Kod ve Python derleme; gerçek Qt entegrasyon ve polkit testi açık. |

## Özellik paketi

- G01: Lutris ve Steam başlatıcılarında profil adı; supervisör PRE'ye iletir; bozuk profil/çakışmada oyun başlatılmaz. Mevcut özel Lutris komut öneki otomatik ezilmez.
- G02 (ilk aşama): DRYRUN kaydedilmiş profil seçimi ve metinsel mevcut/hedef/atlama bilgisi; yapılandırılmış JSON/tablo sunumu sonraki iş.
- G03 (ilk aşama): STATUS kurtarma kayıtları, ayrı güvenli RECOVER düğmesi; ayrıntılı son-hata geçmişi sonraki iş.
- G11: 12 ayar grubu için ana anahtar, debugfs bağlama açık tercih; tüm kapalı senaryosunda test düğümlerinde yazma/snapshot yok.
- G04–G10, G12: bağımsız geliştirme paketleri olarak açık. FPS/latency kazancı iddiası yapılmadı.

## Doğrulama

```sh
bash lutris-game-tune-main/tests/run-tests.sh
python3 lutris-game-tune-main/tests/handoff-regressions.py
```

- 94 mevcut Bash kontrolü ve 29 ek kontrol (bir normal kontrol dahil, toplam 123); gerçek /sys veya /proc ayarı değiştirilmedi.
- İlgili Bash dosyalarının sözdizimi, C wrapper `gcc -O2 -Wall -Wextra -Werror`, değişen Python dosyalarının py_compile kontrolü başarılı.
- Root gerektiren wrapper-test paketi atlandı. pytest bu ortamda yok. Uzak tabanla birebir değişen dosyalar alındı; yerel diğer Python bağımlılıkları eski olduğundan offscreen GUI paketi import sırasında durdu (steam_persona_name). Tam GUI, setuid/polkit, Gentoo, OpenRC/systemd, gerçek NVIDIA/Wi-Fi/PCI/AMD X3D ve CCD donanım testleri yapılmadı.
- İlk kurulumda CCD kapalı ve debugfs otomatik bağlama kapalıdır. Bilinmeyen/kayıp PID/grup/aygıt için sessizce yanlış hedefe yazmak yerine kurtarma kaydı tutulur. Kalıcı süreçler veya eski kimliksiz kayıtlar manuel inceleme gerektirebilir.
