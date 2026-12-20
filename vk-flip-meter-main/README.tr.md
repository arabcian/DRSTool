# ⚠️ SORUMLULUK REDDİ

Bu katman yapay zekâ desteğiyle geliştirilmiş bir projenin parçasıdır. Kullanım riski size aittir. FLM'yi kullanarak oluşabilecek sistem kararsızlığı, GPU kilitlenmesi veya görüntü bozulmalarının sorumluluğunu kabul etmiş olursunuz. Ayrıntılar için üst dizindeki DISCLAIMER.md dosyasına bakın.

---

# FLM — Vulkan Flip Meter / Frame Pacing Katmanı (v3.1 — "auto")

VRR panellerde, özellikle frame generation (DLSS-FG / FSR-FG / MFG) açıkken
kare teslimini düzenleyen, aynı zamanda hassas bir FPS sınırlayıcı olan
Vulkan katmanı.

Varsayılan mod, kare zamanlama ayarlarını otomatik belirler. Steam başlatma seçeneklerinde katmanı etkinleştirin.

```bash
ENABLE_LAYER_cpu_flip_meter=1 %command%
```

## Ne yapar

| Durum | FLM'nin yaptığı |
|---|---|
| `FLM_TARGET_FPS` > 0 | **Limiter**: mutlak zaman çizelgeli FPS sınırı. Ölçüm altyapısı olmadan da çalışır. |
| VRR, MAILBOX/IMMEDIATE | **Floor pacer**: üretilmiş/erken kareleri bir öncekinden asgari aralık geçene kadar tutar; gerçek kareler ve VRR hız değişimleri dokunulmadan geçer. |
| FIFO (vsync açık) | Kadans ölçülür. Sürekli aralıklar = VRR → pacing yapılır. Tazeleme katlarına kilitli aralıklar = sabit tazeleme → dokunulmaz. |
| Küçük swapchain'ler (<640×480) | Yok sayılır (launcher, overlay). |

Otomatik belirlenenler: frame generation çarpanı (1–4x), floor oranı (çarpan
başına kapalı döngü), uyku/spin marjı, hitch eşiği ve toparlanma süresi,
FIFO'da sabit tazeleme / VRR ayrımı. Oyun Vulkan present mode’u
çalışırken değiştirirse katman önceki kadans tahminini sıfırlar.

## Yapılandırma

FLM, `$XDG_CONFIG_HOME/drstool/flm.conf` dosyasını otomatik okur. Standart
konum `~/.config/drstool/flm.conf` yoludur. DRSTool’daki **FLM Yapılandırması**
paneli, **Ortam Değişkenleri** sekmesinde seçili FLM ayarlarını bu dosyaya
aktarabilir. Her satır `ANAHTAR=DEĞER` biçimindedir. `#` ile başlayan satırlar
yorumdur.

```ini
FLM_TARGET_FPS=120
```

Varsayılan dosya, FLM'yi yükleyen tüm süreçlere uygulanır. Oyun başına ayrı
dosya kullanmak için Steam başlatma seçeneklerini şöyle ayarlayın.

```bash
ENABLE_LAYER_cpu_flip_meter=1 FLM_CONFIG=/yol/oyun-flm.conf %command%
```

Mevcut `FLM_*` ortam değişkenleri ve takma adlar çalışmaya devam eder. Önce
yerleşik varsayılanlar, ardından ortam değişkenleri ve son olarak seçilen
dosya uygulanır. Oyun kare sunarken FLM dosyayı saniyede bir kontrol eder.
Canlı bir anahtarı dosyadan silmek, ortam veya varsayılan değere döndürür.
Başlangıç ayarları oyunu yeniden başlattığınızda devreye girer.

| Anahtar | Etkisi |
|---|---|
| `FLM_MODE` | Canlı. `auto` (varsayılan), `latency` (daha gevşek taban aralığı ve daha hızlı toparlanma), `present` (sabit tazelemeli FIFO’da da pacing), `cap` (yalnız FPS sınırı) veya `off` (A/B referansı). |
| `FLM_TARGET_FPS` | Canlı. `0` doğal kadansı kullanır. `1`–`1000` FPS sınırı koyar. |
| `FLM_FLOOR_RATIO` | Canlı. İsteğe bağlı taban oranı, 500–1000. Denetleyici bu değer etrafında ayarlamaya devam eder. |
| `FLM_LOG_LEVEL` | Canlı. `DEBUG`, `INFO`, `WARN` veya `ERROR`. Varsayılan `WARN`, istatistik açıkken `INFO`. |
| `FLM_STATS` | Başlangıç. `1`, ölçülen flip aralıklarının ortalamasını, p99’unu, en yükseğini ve tahmini kare üretimi, güven düzeyi, takılma, ölçüm kaynağı ile örnek kaybını beş saniyede bir yazar. |
| `FLM_CSV` / `FLM_LOG_FILE` | Başlangıç. Flip başına CSV ve tanılama günlüğü yolları. Günlük varsayılan olarak stderr'e gider. Her başlatma `FLM_CSV` dosyasını baştan yazar ve her satırda benzersiz oturum kimliği kullanır; yoldaki `%p` süreç kimliğine dönüşür (her başlatmaya ayrı dosya). Çalışan başka bir sürecin yazdığı yol için `<yol>.2` vb. kullanılır ve günlük gerçekten yazılan dosyayı bildirir. |
| `FLM_MFG_MULTIPLIER` | Başlangıç. `0` zamanlama örüntüsünden temkinli tahmin yapar. `1`–`4` profil çarpanını sabitler; tek tek karelerin kökenini doğrulamaz. |
| `FLM_RT_PRIORITY` / `FLM_MEASURE_CPU` | Başlangıç. Ölçüm iş parçacığı için SCHED_FIFO önceliği ve CPU listesi (ör. `0-3,8`). Varsayılan olarak uygulamanın zamanlama ve CPU affinity ayarları devralınır. |

`FLM_PROFILE=vrr|mfg|latency|cap|off` ve `FLM_MODE=limiter` takma adları geçerlidir.

## Çalıştığını doğrulama

Yapılandırma dosyasına `FLM_STATS=1` ve isteğe bağlı olarak
`FLM_LOG_FILE=/tmp/flm.log` yazıp oyunu başlatın. `STATS` satırı tahmini MFG
çarpanını, etkin taban oranını ve FIFO kararını gösterir. Taban oranı sıfırsa
o swapchain’de floor pacer devre dışıdır. `Measurement backend` günlük
satırı ölçüm kaynağını gösterir. FLM, zamanlama kayıtlarını kendisi
yönetebildiğinde `VK_GOOGLE_display_timing` üzerinden sürücünün sunum zaman
damgalarını kullanır. Bu kayıtlar alınamazsa ve `VK_KHR_present_wait`
kullanılabiliyorsa sunum zamanı beklemenin tamamlanmasından tahmin edilir.
FPS sınırı her iki ölçüm yolu olmadan da çalışır.

A/B karşılaştırması için `FLM_CSV` yolları farklı iki dosya kullanın. Referans
dosyasına `FLM_MODE=off` yazın ve iki koşuda da aynı sahneyi ölçün. Shader
derlemesi tamamlandıktan sonraki `interval_ns` değerlerinin p99’unu ve standart
sapmasını karşılaştırın. CSV seçildiyse kapalı modda ve FPS sınırlayıcıyla da
kayıt alınır.

Yeni CSV şemasında yalnızca `event=frame` satırları normal kare aralığıdır.
250 ms üzerindeki `long_gap` satırları ham boşluk süresini saklar; kaynak
uygulama duraklaması veya gerçek takılma olabilir, kesinlik yoktur. `immediate`,
`timeout`, `batch_loss` ve diğer süreksizlik olayları güvenilir olmayan aralıkları
belirtir. `loss_total` kayıp kayıtları, `summary` başarılı gönderim sayısını
raporlar. Geçerli aralık/gönderim oranı düşükse karşılaştırmayı güvenilir saymayın;
MAILBOX doğal olarak bazı gönderimleri değiştirebilir. Ani süreç sonlandırması
son özeti engelleyebilir. `source` sürücü zaman damgası (`display_timing`) ile
beklemeden tahmin edilen zamanları (`present_wait`) ayırır.

`slot` gerçek başarılı gönderim sırası, `present_id` Vulkan kimliğidir.
`arrival_ns` ve `input_interval_ns` bekleme öncesi geliş zamanı ve aralığıdır.
`pacing=1` taban veya FPS sınırı mekanizmasının etkin olduğunu gösterir; fiilî
bekleme için `held` ve `wait_ns` kullanılır. Bu bekleme uçtan uca giriş
gecikmesi değildir. Seri sunumlarda önceki yapay beklemeyi tahminden ayırmak
üzere `previous_wait_ns` de kaydedilir. Vulkan kare kökeni sağlamadığı için
`is_fake=-1` (bilinmiyor); `estimated_fake` ayrı tahmindir (-1 bilinmiyor,
0 muhtemelen doğal, 1 muhtemelen üretilmiş). `mfg_confidence`: 0 belirsiz,
40 önceki beklemeyle düzeltilen tahmin, 70 güçlü kümelenme tahmini,
100 kullanıcı/profil çarpanı (köken doğrulaması değildir).

`session_id` zincir yeniden oluşturulsa da süreç başlatmasını tanımlar.
Analizci eski ve yeni şemayı okur; dosya baştan yazıldıysa tamamını, gerçekten
ekleme yapıldıysa yalnızca yeni satırları sayar. Eski şemada tamamen aynı byte
önekine sahip yeniden yazmayı eklemeden ayırmak mümkün değildir.

AUTO/LATENCY belirsiz örüntüde yalnızca çok kısa kare aralıklarına temkinli
müdahale eder. Güçlü kümelenme için iki pencere gerekir. Bekleme öncesi veri
varsa periyodik sert yarım-taban ölçümü yapılmaz; veri yoksa kısa ve kademeli
gevşetme kullanılır. FIFO kararı zincir/sunum modu veya sürücünün bildirdiği
yenileme periyodu değişince yeniden değerlendirilir; FLM'nin kendi düzenlediği
çıktı sabit yenilemenin kanıtı sayılmaz.

## v2.x'ten geçiş

| v2.x | v3.0 |
|---|---|
| `FLM_PROFILE=mfg` / `vrr` | hiçbir şey (varsayılan) |
| `FLM_MODE=limiter FLM_TARGET_FPS=N` | `FLM_TARGET_FPS=N` |
| `FLM_PACE_FIFO=1` | otomatik (VRR kadans tespiti); zorlamak için `FLM_MODE=present` |
| `FLM_FLOOR_*`, `FLM_SPIN_*`, `FLM_HITCH_*`, `FLM_PROBE_*`, `FLM_WARMUP_FRAMES`, `FLM_PRESENT_LEAD_NS`, `FLM_DRIFT_TOLERANCE_NS`, `FLM_PACE_POINT`, `FLM_STATS_INTERVAL`, `FLM_CSV_SYNC_S` | silin — artık dahili |
