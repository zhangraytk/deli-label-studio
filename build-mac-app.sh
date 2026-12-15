#!/usr/bin/env bash
# Build a Finder-launchable app using DELI_PYTHON or Python on PATH.
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
if [[ -n "${DELI_PYTHON:-}" ]]; then
  PYTHON="$DELI_PYTHON"
else
  PYTHON=""
  for candidate in python3.14 python3; do
    if command -v "$candidate" >/dev/null 2>&1 && \
        "$candidate" -c 'import sys; sys.exit(sys.version_info < (3, 10))'; then
      PYTHON="$(command -v "$candidate")"
      break
    fi
  done
fi
if [[ -z "$PYTHON" ]] || ! "$PYTHON" -c 'import sys; sys.exit(sys.version_info < (3, 10))'; then
  printf '需要可用的 Python 3.10+；请设置 DELI_PYTHON 为解释器路径。\n' >&2
  exit 1
fi
if ! "$PYTHON" -c 'from PIL import Image, ImageDraw'; then
  printf '所选 Python 缺少可用的 Pillow：%s\n请用该解释器安装 requirements.txt 后重试。\n' "$PYTHON" >&2
  exit 1
fi
xcrun clang -fobjc-arc -framework Foundation -framework IOBluetooth \
  "$ROOT/analysis/mac-spp-client.m" -o "$ROOT/analysis/mac-spp"
swift build --package-path "$ROOT/macapp" -c release
BIN_DIR="$(swift build --package-path "$ROOT/macapp" -c release --show-bin-path)"
"$PYTHON" - "$ROOT" "$BIN_DIR" <<'PY'
import plistlib
import shutil
import sys
from pathlib import Path
from PIL import Image, ImageDraw

root, binaries = map(Path, sys.argv[1:])
app = root / 'dist' / '得力趣贴贴.app'
contents = app / 'Contents'
resources = contents / 'Resources'
macos = contents / 'MacOS'
backend = resources / 'Backend'
macos.mkdir(parents=True, exist_ok=True)
resources.mkdir(parents=True, exist_ok=True)
package = backend / 'labelprinter'
shutil.copytree(root / 'labelprinter', package, dirs_exist_ok=True,
                ignore=shutil.ignore_patterns('__pycache__', '*.pyc', '.DS_Store'))
helpers = backend / 'analysis'
helpers.mkdir(parents=True, exist_ok=True)
for name in ('mac_cli.py', 'mac_rfid.py', 'q1a_ss_capture.py', 'printer_controls.py', 'device_session.py', 'mac-spp'):
    shutil.copy2(root / 'analysis' / name, helpers / name)
shutil.copy2(binaries / 'DeliLabelStudio', macos / 'DeliLabelStudio')
(macos / 'DeliLabelStudio').chmod(0o755)

# Draw a crisp native-sized printer badge; ICNS embeds all Finder/Dock sizes.
image = Image.new('RGBA', (1024, 1024))
draw = ImageDraw.Draw(image)
draw.rounded_rectangle((36, 36, 988, 988), radius=214, fill='#45B893')
draw.rounded_rectangle((283, 192, 741, 500), radius=28, fill='#F8FFFC')
draw.rounded_rectangle((194, 350, 830, 721), radius=83, fill='#203D36')
draw.ellipse((718, 402, 754, 438), fill='#63E4B8')
draw.rounded_rectangle((295, 550, 729, 829), radius=24, fill='#F8FFFC')
for y, end in ((616, 655), (681, 617), (746, 655)):
    draw.rounded_rectangle((365, y, end, y + 19), radius=9, fill='#45B893')
image.save(resources / 'AppIcon.icns', sizes=[(16,16), (32,32), (64,64), (128,128), (256,256), (512,512), (1024,1024)])
info = {
    'CFBundleExecutable': 'DeliLabelStudio',
    'CFBundleIdentifier': 'local.deli.LabelStudio',
    'CFBundleName': '得力趣贴贴',
    'CFBundleDisplayName': '得力趣贴贴',
    'CFBundlePackageType': 'APPL',
    'CFBundleShortVersionString': '1.0.0',
    'CFBundleVersion': '1',
    'CFBundleIconFile': 'AppIcon',
    'LSMinimumSystemVersion': '13.0',
    'NSHighResolutionCapable': True,
    'NSBluetoothAlwaysUsageDescription': '连接得力标签打印机并打印你编辑的标签。',
    'NSBluetoothPeripheralUsageDescription': '连接得力标签打印机。',
}
with (contents / 'Info.plist').open('wb') as handle:
    plistlib.dump(info, handle)
(contents / 'PkgInfo').write_bytes(b'APPL????')
print(app)
PY
APP="$ROOT/dist/得力趣贴贴.app"
codesign --force --deep --sign - "$APP"
codesign --verify --deep --strict "$APP"
/usr/bin/ditto -c -k --sequesterRsrc --keepParent "$APP" "$ROOT/dist/得力趣贴贴-Mac.zip"
printf '已生成：%s\n' "$APP"
