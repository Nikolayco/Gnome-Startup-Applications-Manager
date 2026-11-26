#!/bin/bash

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

echo "Kaldırılıyor / Uninstalling GNOME Startup Applications Manager..."
echo ""

# Kullanıcının kendi eklediği başlangıç öğelerinin runner.py silindikten sonra da
# çalışmaya devam etmesi için GSAM sarmalayıcılarını güvenli biçimde çöz:
if [ -f "$SCRIPT_DIR/baslangic-yoneticisi.py" ]; then
    python3 "$SCRIPT_DIR/baslangic-yoneticisi.py" --unwrap-autostart 2>/dev/null || true
elif [ -x "$HOME/.local/bin/baslangic-yoneticisi" ] && grep -q -- "--unwrap-autostart" "$HOME/.local/bin/baslangic-yoneticisi" 2>/dev/null; then
    "$HOME/.local/bin/baslangic-yoneticisi" --unwrap-autostart 2>/dev/null || true
fi

# Uygulama binary
rm -f "$HOME/.local/bin/baslangic-yoneticisi"
echo "✓ Uygulama dosyası kaldırıldı."

# Çeviri dosyaları (hem eski hem yeni konum)
rm -rf "$HOME/.local/bin/locale"
echo "✓ Çeviri dosyaları kaldırıldı."

# Uygulama verisi (PID, settings, runner.py, logs, locale)
rm -rf "$HOME/.local/share/Gnome-Startup-Applications-Manager/"
echo "✓ Uygulama verileri kaldırıldı."

# .desktop launcher (hem yeni Wayland/X11 kimliği hem eski dosya adı)
rm -f "$HOME/.local/share/applications/io.github.nikolayco.StartupManager.desktop"
rm -f "$HOME/.local/share/applications/baslangic-yoneticisi.desktop"
update-desktop-database "$HOME/.local/share/applications" 2>/dev/null || true
echo "✓ Uygulama başlatıcısı kaldırıldı."

# Zamanlayıcı (systemd user timers/services created by the app)
for f in "$HOME/.config/systemd/user/gsam-"*.timer "$HOME/.config/systemd/user/gsam-"*.service; do
    [ -f "$f" ] && systemctl --user disable --now "$(basename "$f")" 2>/dev/null || true
    rm -f "$f"
done
systemctl --user daemon-reload 2>/dev/null || true
echo "✓ Zamanlanmış görevler kaldırıldı."

# Uygulamanın kendi tray autostart girdisi
rm -f "$HOME/.config/autostart/gsam-"*.desktop
echo "✓ Autostart girdileri temizlendi."

echo ""
echo "✅ Tamamlandı! / Uninstallation complete!"
echo "   Kendi eklediğiniz başlangıç uygulamaları korunarak bağımsız hale getirildi."
echo "   Your own startup entries were preserved as standalone commands."
