#!/bin/bash
set -e

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
BIN_DIR="$HOME/.local/bin"
APPS_DIR="$HOME/.local/share/applications"
DATA_DIR="$HOME/.local/share/Gnome-Startup-Applications-Manager"

echo "Kuruluyor / Installing GNOME Startup Applications Manager..."
echo ""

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
