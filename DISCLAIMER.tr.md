# Sorumluluk reddi ve risklerin kabulü

## ⚠️ Kullanım riski size aittir

**Bu yazılım, açık veya örtülü hiçbir garanti olmaksızın olduğu gibi sunulur.** DRSTool'u indirerek, kurarak veya kullanarak aşağıdaki koşulları açıkça kabul etmiş olursunuz.

### 1. Risklerin kabulü

- Yazılımı kullanmanın tüm riski size aittir.
- Aracı kullanmanın aşağıdakiler dahil tüm sonuçlarından siz sorumlusunuz.
  - Sürücünün çökmesi veya sistemin kararsız çalışması
  - GPU'nun kilitlenmesi, sıcaklık nedeniyle hız düşürmesi veya sıcaklığın kontrolsüz biçimde artması
  - Verilerin kaybolması veya bozulması
  - GPU, bellek veya güç besleme donanımının hasar görmesi
  - Sistemin donması ve donanımdan yeniden başlatma gerekmesi
  - Görüntü çıkışının kesilmesi
  - Uç durumlarda aygıtın kullanılamaz hâle gelmesi

### 2. Garanti verilmez

- Belirli bir amaca uygunluk, satılabilirlik, hak ihlali bulunmaması ve doğruluk dahil hiçbir konuda garanti verilmez.
- Aracın ürettiği ayarların doğru veya güvenli olacağı, önerilen değerlerin donanımınızla çalışacağı, arayüzün sürücü davranışını doğru yansıtacağı ya da değişikliklerin hemen veya daha sonra donanım arızasına yol açmayacağı taahhüt edilmez.

### 3. Yapay zekâ desteği

- **Proje, Claude (Anthropic) kullanılarak yapay zekâ desteğiyle geliştirilmiştir.**
- Yapay zekânın ürettiği kod incelenmiş ve test edilmiştir. Kodda yine de testlerde saptanmayan hatalar, öngörülmeyen uç durumlar, güvenlik sorunları, güvensiz kod kalıpları, performans gerilemeleri, bellek sızıntıları veya API davranışı hakkında yanlış varsayımlar bulunabilir.

### 4. Sürücü ayarlarının karmaşıklığı

NVIDIA sürücü ayarları **düşük düzeylidir ve belgelenmemiştir**. Yanlış değerler şu sonuçlara yol açabilir.

- GPU hemen kilitlenebilir ve donanımdan yeniden başlatma gerekebilir.
- Görüntü belleği veya VRAM'in durumu bozulabilir.
- Isıl koruma tetiklenebilir. Sıcaklığa bağlı hız düşürme devre dışıysa kalıcı ısıl hasar oluşabilir.
- Ayarlar, diğer sürücü ayarlarıyla veya sistem yapılandırmasıyla beklenmedik biçimde etkileşebilir.
- DXVK-NVAPI'nin iç durumu bozulabilir ve araç kapatıldıktan sonra da çökmeler sürebilir.

### 5. Sorumluluk

**Geliştiriciler, katkıda bulunanlar ve yapay zekâ yardımcıları** aşağıdakilerden sorumlu tutulamaz.

- Yazılımın kullanımından doğan doğrudan veya dolaylı zararlar
- Veri kaybı veya dosyaların bozulması
- Donanım onarım veya değiştirme masrafları
- İş kesintisi veya üretkenlik kaybı
- Sonuç olarak doğan, arızi veya özel zararlar

### 6. Test önerileri

1. Önce kritik olmayan bir sistemde deneyin (eski bir dizüstü bilgisayar, sanal makine veya yedek masaüstü bilgisayar).
2. Bir veya iki ayarı etkinleştirerek başlayın. Yeni ayarlar eklemeden önce sistemin kararlı çalıştığını doğrulayın.
3. Kurtarma için hazırlık yapın. Tüm ortam değişkenlerini terminalden nasıl kaldıracağınızı öğrenin, bir canlı USB veya kurtarma ortamı bulundurun ve gerekirse sistemi donanımdan yeniden başlatmaya hazır olun.
4. Sıcaklıkları ve güç tüketimini izleyin. Beklenmedik sıcaklık artışlarına ve güç sıçramalarına dikkat edin.
5. Geri alabilmek için değiştirdiğiniz ayarları kaydedin.

### 7. Sorun giderme

Sürücü çöker, sistem kilitlenir veya görüntü bozulursa şu adımları izleyin.

1. DRSTool'un oluşturduğu tüm ortam değişkenlerini kaldırın.
2. Görüntü sunucusunu yeniden başlatın (ör. `systemctl restart sddm`) veya sistemi yeniden başlatın.
3. X/Wayland başlamazsa bir TTY açın, tüm `DXVK_*`, `VKD3D_*` ve `__GL_*` değişkenlerini kaldırın ve tekrar oturum açın.
4. Son çare olarak sistemi kurtarma veya bakım modunda başlatın ve DRSTool'un eklediği ortam değişkenlerini başlatma betiklerinizden elle kaldırın.

### 8. Geçerli hukuk

Bu metin hukuki danışmanlık niteliği taşımaz. Sorumluluk muafiyetinin uygulanabilirliği yargı bölgesine göre değişir. Ağır ihmal gibi nedenlerle sorumluluğun tümüyle kaldırılamadığı yargı bölgelerinde sorumluluk, yasaların izin verdiği en geniş ölçüde sınırlanır.

## Özet

Sistem çökmesi veya GPU hasarı riskini, sürücü sorunlarını gidermeyi, görüntü çıkışına ya da sisteme erişimi kaybetme olasılığını ve sorun çıkarsa destek sunamayacağımızı kabul edemiyorsanız bu aracı kullanmayın.

**Devam ederseniz tüm riskleri bilerek ve kendi isteğinizle üstlenmiş olursunuz.**
