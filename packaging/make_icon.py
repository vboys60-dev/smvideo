"""畫出 app 圖示（原創：剪開的膠卷），輸出 1024×1024 PNG。用法：python make_icon.py <輸出.png>"""

import sys

import AppKit

SIZE = 1024


def rgb(r: int, g: int, b: int):
    return AppKit.NSColor.colorWithSRGBRed_green_blue_alpha_(r / 255, g / 255, b / 255, 1)


def rounded(x: float, y: float, w: float, h: float, radius: float):
    return AppKit.NSBezierPath.bezierPathWithRoundedRect_xRadius_yRadius_(((x, y), (w, h)), radius, radius)


rep = AppKit.NSBitmapImageRep.alloc().initWithBitmapDataPlanes_pixelsWide_pixelsHigh_bitsPerSample_samplesPerPixel_hasAlpha_isPlanar_colorSpaceName_bytesPerRow_bitsPerPixel_(
    None, SIZE, SIZE, 8, 4, True, False, AppKit.NSCalibratedRGBColorSpace, 0, 0
)
AppKit.NSGraphicsContext.setCurrentContext_(AppKit.NSGraphicsContext.graphicsContextWithBitmapImageRep_(rep))

AppKit.NSGradient.alloc().initWithStartingColor_endingColor_(rgb(20, 62, 92), rgb(38, 128, 138)).drawInBezierPath_angle_(
    rounded(100, 100, 824, 824, 186), 90
)

# 兩段膠卷，中間是切口
for x in (190, 542):
    rgb(245, 240, 228).set()
    rounded(x, 332, 292, 360, 28).fill()
    rgb(24, 74, 100).set()
    for i in range(4):
        for y in (356, 624):
            rounded(x + 24 + i * 66, y, 44, 44, 10).fill()
    rounded(x + 30, 430, 232, 164, 18).fill()

# 斜的剪切線
cut = AppKit.NSBezierPath.bezierPath()
cut.moveToPoint_((462, 236))
cut.lineToPoint_((562, 788))
cut.setLineWidth_(30)
cut.setLineCapStyle_(1)  # round
rgb(255, 176, 59).set()
cut.stroke()

png = rep.representationUsingType_properties_(AppKit.NSBitmapImageFileTypePNG, {})
png.writeToFile_atomically_(sys.argv[1], True)
