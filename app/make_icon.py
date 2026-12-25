"""Generate CutPilot multi-resolution .ico icon and default_logo.png."""
from pathlib import Path
from PIL import Image, ImageDraw

APP_DIR = Path(__file__).resolve().parent
STUDIO_HOME = APP_DIR.parent
OUT_ICO = APP_DIR / "cutpilot.ico"
OUT_LOGO = STUDIO_HOME / "engine/assets/default_logo.png"

SIZE = 256
img = Image.new("RGBA", (SIZE, SIZE), (0, 0, 0, 0))
d = ImageDraw.Draw(img)

# Chamfered dark carbon badge (#17191D) with CutPilot blue border (#83A9FF)
d.polygon(
    [(30, 12), (244, 12), (244, 210), (210, 244), (12, 244), (12, 30)],
    fill=(23, 25, 29, 255),
    outline=(131, 169, 255, 255),
    width=12,
)
# Inner subtle panel accent
d.polygon(
    [(42, 28), (228, 28), (228, 200), (200, 228), (28, 228), (28, 42)],
    fill=(30, 33, 40, 255),
)
# Dynamic blue play triangle (#83A9FF)
d.polygon([(86, 68), (194, 128), (86, 188)], fill=(131, 169, 255, 255))
# Subtle accent sparks (#FF6B1A + #00E5FF)
d.polygon([(190, 38), (220, 38), (206, 64), (176, 64)], fill=(0, 229, 255, 255))
d.polygon([(164, 38), (184, 38), (172, 60), (152, 60)], fill=(255, 107, 26, 255))

OUT_LOGO.parent.mkdir(parents=True, exist_ok=True)
img.save(OUT_LOGO, format="PNG")
img.save(
    OUT_ICO,
    format="ICO",
    sizes=[(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)],
)
print("Icon generated:", OUT_ICO)
print("Default logo generated:", OUT_LOGO)
