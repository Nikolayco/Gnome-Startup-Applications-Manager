#!/bin/bash
set -e

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
BIN_DIR="$HOME/.local/bin"
APPS_DIR="$HOME/.local/share/applications"
DATA_DIR="$HOME/.local/share/Gnome-Startup-Applications-Manager"

echo "Kuruluyor / Installing GNOME Startup Applications Manager..."
echo ""

# Eksik GTK 4 / Libadwaita Python bağlamalarını (özellikle Linux Mint Cinnamon için) kontrol et ve kur
if [ "${GSAM_SKIP_DEPS:-0}" != "1" ] && ! python3 -c "import gi; gi.require_version('Gtk', '4.0'); gi.require_version('Adw', '1')" >/dev/null 2>&1; then
    echo "⚙ Eksik sistem kütüphaneleri algılandı (GTK 4 / Libadwaita), kuruluyor..."
    if command -v apt-get >/dev/null 2>&1; then
        sudo apt-get update && sudo apt-get install -y python3-gi gir1.2-gtk-4.0 gir1.2-adw-1 gir1.2-ayatanaappindicator3-0.1 || true
    elif command -v dnf >/dev/null 2>&1; then
        sudo dnf install -y python3-gobject gtk4 libadwaita libayatana-appindicator-gtk3 || true
    elif command -v pacman >/dev/null 2>&1; then
        sudo pacman -Sy --noconfirm python-gobject gtk4 libadwaita libayatana-appindicator || true
    elif command -v zypper >/dev/null 2>&1; then
        sudo zypper install -y python3-gobject typelib-1_0-Gtk-4_0 typelib-1_0-Adw-1 || true
    fi
fi

# Sürümü doğrudan Python motorundan tek kaynaktan al
VER="$(python3 "$SCRIPT_DIR/baslangic-yoneticisi.py" --version)"

# Binary
mkdir -p "$BIN_DIR"
cp "$SCRIPT_DIR/baslangic-yoneticisi.py" "$BIN_DIR/baslangic-yoneticisi"
chmod +x "$BIN_DIR/baslangic-yoneticisi"

# Versiyonu kurulu dosyaya göm (her açılışta git çağrısını önler)
sed -i "s/VERSION = \"AUTO_VERSION\"/VERSION = \"$VER\"/g" "$BIN_DIR/baslangic-yoneticisi"

echo "✓ Uygulama yüklendi (Sürüm: $VER)."

# Çeviri dosyaları (XDG standart veri dizinine kur + eski ~/.local/bin/locale kalıntısını temizle)
rm -rf "$BIN_DIR/locale" "$DATA_DIR/locale"
mkdir -p "$DATA_DIR"
cp -r "$SCRIPT_DIR/locale" "$DATA_DIR/locale"
echo "✓ Çeviri dosyaları kuruldu."

# .desktop (Wayland app_id + X11 StartupWMClass + tam binary yolu ile PATH bağımsız)
mkdir -p "$APPS_DIR"
rm -f "$APPS_DIR/baslangic-yoneticisi.desktop"
cp "$SCRIPT_DIR/baslangic-yoneticisi.desktop" "$APPS_DIR/io.github.nikolayco.StartupManager.desktop"
sed -i "s|^Exec=baslangic-yoneticisi$|Exec=$BIN_DIR/baslangic-yoneticisi|" "$APPS_DIR/io.github.nikolayco.StartupManager.desktop"
update-desktop-database "$APPS_DIR" 2>/dev/null || true
echo "✓ Uygulama kısayolu oluşturuldu (App Grid — X11 & Wayland)."

echo ""
echo "✅ Tamamlandı! / Installation complete!"
