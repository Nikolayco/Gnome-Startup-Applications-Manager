# GNOME Başlangıç Uygulamaları Yöneticisi

🌍 **Türkçe | [English](README.md) | [Русский](README.ru.md) | [Български](README.bg.md)**

---

> Hem GNOME başlangıç uygulamalarını yönetebilen hem de gerçek anlamda bir görev zamanlayıcı olarak çalışabilen — belirli aralıklarla, açılışta veya belirli bir saatte script çalıştırabilen — tek bir uygulama aradım. Böyle bir şey bulamadım, o yüzden kendim geliştirdim.

![GNOME Startup Applications Manager Screenshot](images/image1.png)

---

`systemd --user` altyapısıyla tam kapsamlı bir **Görev Zamanlayıcı** ve entegre **Kayıt (Log) Görüntüleyici** içeren, modern **GTK 4 + Libadwaita** tabanlı başlangıç uygulamaları yöneticisi. Tamamen Python ile yazılmıştır — sıfır harici PyPI bağımlılığı vardır; **GNOME (Wayland & X11)** ve **Linux Mint Cinnamon (Mint 21 & Mint 22)** dahil tüm XDG uyumlu masaüstlerinde sorunsuz çalışır.

Uygulama **sistem dilinizi ve açık/koyu temanızı otomatik olarak algılar**; Türkçe, İngilizce, Rusça veya Bulgarca olarak açılır.

---

## ✨ Özellikler

### Başlangıç Yöneticisi
- **Modern GTK 4 + Libadwaita Arayüzü** — GNOME açık/koyu tema uyumu, tekil örnek (single-instance) çalışma ve bildirim (toast) desteği
- **Gerçek Uygulama İkonları** — ters-DNS temalı ikonları (`org.gnome.*`), Flatpak ikonlarını ve özel dosya yolu ikonlarını gösterir
- **Canlı Durum & Alt-Süreç Ağacı Kaynak Kullanımı** — tüm alt süreçleri kapsayan gerçek zamanlı CPU (%) ve RAM (MB/GB) takibi
- **Çoklu Seçim** — birden fazla uygulamayı aynı anda başlatın, durdurun veya silin
- **Güvenli Durdurma** — doğrulanmış PID dosyalarıyla önce nazik `SIGTERM`, gerekirse kontrollü sonlandırma uygular; asla yanlış süreci öldürmez
- **Sistem Girdilerini Bozmayan Yönetim** — sistem uygulamalarını açıp kapatırken `OnlyShowIn`, `AutostartCondition` ve `X-GNOME-Autostart-Phase` anahtarlarını korur; kullanıcı ayarını sıfırlama veya Polkit (`pkexec`) ile kalıcı silme seçeneği sunar
- **Terminal Modu (Wayland & X11)** — `gnome-terminal`, `ptyxis`, `kgx`, `xfce4-terminal`, `x-terminal-emulator` ve `xterm` desteği
- **Başlangıç Gecikmesi & Mini Kod Editörü** — saniye cinsinden gecikme ayarı veya doğrudan uygulama içinden Bash script yazabilme

### Görev Zamanlayıcısı (Cron Alternatifi)
- **Aralıklı** — her N saniye / dakika / saat / gün / haftada bir güvenilir tetikleme (`OnActiveSec` + `OnUnitActiveSec`)
- **Takvim** — her gün, haftanın seçili günleri (`Pzt`–`Paz`), belirli bir tarih veya gelişmiş `OnCalendar` ifadeleri (`systemd-analyze` doğrulamalı)
- **Boot & Login** — sistem açılışında (Lingering ile oturum açmadan arka planda) veya oturum açıldığında çalıştırma
- **Güvenli Düzenleme & `%` Kaçışı** — `date +%Y-%m-%d` gibi ifadeleri otomatik korur; hatalı düzenlemelerde mevcut görevi silmek yerine geri yükler
- **Manuel Tetikleme & Lingering** — "Şimdi Çalıştır" ile anında test ve Ayarlar'dan tek tıkla `loginctl enable-linger`

### Kayıtlar & Sistem Entegrasyonu
- **Entegre Kayıtlar (Logs) Sekmesi** — başlangıç uygulamalarının çıktı kayıtlarını ve zamanlanmış görevlerin `journalctl --user` günlüklerini tek ekrandan inceleyin ve temizleyin
- **Sistem Çekmecesi (AppIndicator & Linux Mint XApp)** — arka planda sessiz çalışma, Hızlı Başlat menüsü ve "Oturum Açılışında Çekmecede Başlat" seçeneği (`AyatanaAppIndicator3` ve Mint `XApp.StatusIcon` destekli)
- **Linux Mint Cinnamon & GNOME Tam Uyumu** — `Mint-Y-Dark` koyu tema algılama, `X-Cinnamon` başlangıç anahtarları, `Libadwaita 1.1+` ve saf GTK 4 geri dönüş desteği
- **Güvenli Kaldırma** — uygulamayı kaldırsanız bile kendi eklediğiniz başlangıç uygulamaları bağımsız komutlara dönüştürülerek çalışmaya devam eder
- **Çoklu Dil** — Türkçe 🇹🇷, İngilizce 🇬🇧, Rusça 🇷🇺, Bulgarca 🇧🇬

---

## ⌨️ Klavye Kısayolları

| Kısayol | İşlev |
|---------|-------|
| `Ctrl + N` | Yeni başlangıç uygulaması / zamanlanmış görev ekle |
| `Ctrl + E` | Seçili öğeyi düzenle |
| `Ctrl + S` | Seçili uygulamayı başlat / görevi çalıştır |
| `Ctrl + K` | Seçili uygulamayı durdur |
| `Ctrl + L` | Seçili öğenin kayıtlarını (log) göster |
| `Ctrl + F` | Arama kutusuna odaklan |
| `F5` | Durumu ve listeleri yenile |
| `Delete` | Seçili öğeleri sil |

---

## 🚀 Kurulum

```bash
([ -d Gnome-Startup-Applications-Manager ] && git -C Gnome-Startup-Applications-Manager pull || git clone https://github.com/Nikolayco/Gnome-Startup-Applications-Manager.git); cd Gnome-Startup-Applications-Manager && bash install.sh
```

Bu komut uygulamayı `~/.local/bin` dizinine kurar ve **GNOME Uygulama Izgarasına (App Grid)** otomatik olarak ekler.

**Komut Satırı Seçenekleri:** `baslangic-yoneticisi [--tray] [--version] [--help]`

**Gereksinimler:** Python 3.8+, GTK 4 (`gir1.2-gtk-4.0`), `systemd` *(Libadwaita `gir1.2-adw-1` ve sistem çekmecesi paketleri `install.sh` tarafından eksikse otomatik kurulur; Linux Mint `gir1.2-xapp-1.0` yerleşik desteklenir)*

---

## 🗑️ Kaldırma

```bash
([ -d Gnome-Startup-Applications-Manager ] && git -C Gnome-Startup-Applications-Manager pull || git clone https://github.com/Nikolayco/Gnome-Startup-Applications-Manager.git); cd Gnome-Startup-Applications-Manager && bash uninstall.sh
```

> **Not:** Kendi eklediğiniz `.desktop` başlangıç uygulamaları silinmez; sarmalanmış öğeler otomatik olarak bağımsız komutlara dönüştürülür ve sorunsuz çalışmaya devam eder.

---

*Geliştirici: Nikolayco*
