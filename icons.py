"""Shared G artwork and owned native icons; no Logitech assets are redistributed."""
import ctypes as c
from ctypes import wintypes as w
import os
from pathlib import Path

from PIL import Image, ImageChops, ImageDraw, ImageFont


def render_g_icon(size=32):
    """Render the compact indicator's cyan G and dark glass circle at any icon size."""
    scale = 4
    side = size * scale
    image = Image.new('RGBA', (side, side))
    mask = Image.new('L', image.size)
    draw = ImageDraw.Draw(mask)
    inset = max(1, side // 32)
    circle = (inset, inset, side-inset-1, side-inset-1)
    draw.ellipse(circle, fill=255)
    gradient = Image.linear_gradient('L').resize(image.size)
    top = Image.new('RGBA', image.size, (65, 84, 109, 255))
    bottom = Image.new('RGBA', image.size, (20, 29, 44, 255))
    fill = Image.composite(bottom, top, gradient)
    fill.putalpha(mask)
    image.alpha_composite(fill)
    rim = ImageDraw.Draw(image)
    rim.ellipse(circle, outline=(197, 224, 246, 155), width=max(1, scale//2))
    rim.arc((inset+scale, inset+scale, side-inset-scale-1, side-inset-scale-1),
            200, 320, fill=(233, 246, 255, 76), width=scale)
    font_path = Path(os.environ.get('WINDIR', r'C:\Windows')) / 'Fonts' / 'segoeuib.ttf'
    font = ImageFont.truetype(str(font_path), round(side*0.59))
    # Anchor by the glyph's ink, rather than its ascender metrics, to keep G centred.
    bounds = font.getbbox('G')
    x = (side-(bounds[2]-bounds[0]))/2-bounds[0]
    y = (side-(bounds[3]-bounds[1]))/2-bounds[1]
    rim.text((round(x), round(y)), 'G', font=font, fill=(73, 210, 255, 255))
    return image.resize((size, size), Image.Resampling.LANCZOS)


class BITMAPINFO(c.Structure):
    _fields_ = [('size', w.DWORD), ('width', w.LONG), ('height', w.LONG),
                ('planes', w.WORD), ('bits', w.WORD), ('compression', w.DWORD),
                ('image_size', w.DWORD), ('xppm', w.LONG), ('yppm', w.LONG),
                ('used', w.DWORD), ('important', w.DWORD)]


class ICONINFO(c.Structure):
    _fields_ = [('is_icon', w.BOOL), ('x_hotspot', w.DWORD), ('y_hotspot', w.DWORD),
                ('mask', w.HBITMAP), ('color', w.HBITMAP)]


def create_g_hicon(size=32):
    """Create an owned HICON; callers must eventually call destroy_hicon."""
    user = c.WinDLL('user32', use_last_error=True)
    gdi = c.WinDLL('gdi32', use_last_error=True)
    user.GetDC.argtypes = [w.HWND]; user.GetDC.restype = w.HDC
    user.ReleaseDC.argtypes = [w.HWND, w.HDC]
    user.CreateIconIndirect.argtypes = [c.POINTER(ICONINFO)]
    user.CreateIconIndirect.restype = w.HICON
    gdi.CreateDIBSection.argtypes = [w.HDC, c.POINTER(BITMAPINFO), w.UINT,
                                   c.POINTER(c.c_void_p), w.HANDLE, w.DWORD]
    gdi.CreateDIBSection.restype = w.HBITMAP
    gdi.CreateBitmap.argtypes = [c.c_int, c.c_int, w.UINT, w.UINT, c.c_void_p]
    gdi.CreateBitmap.restype = w.HBITMAP
    gdi.DeleteObject.argtypes = [w.HANDLE]
    screen = user.GetDC(None)
    if not screen:
        raise c.WinError(c.get_last_error())
    color = mask = None
    try:
        info = BITMAPINFO(c.sizeof(BITMAPINFO), size, -size, 1, 32, 0, size*size*4, 0, 0, 0, 0)
        pixels = c.c_void_p()
        color = gdi.CreateDIBSection(screen, c.byref(info), 0, c.byref(pixels), None, 0)
        if not color:
            raise c.WinError(c.get_last_error())
        red, green, blue, alpha = render_g_icon(size).split()
        image = Image.merge('RGBA', (ImageChops.multiply(red, alpha),
            ImageChops.multiply(green, alpha), ImageChops.multiply(blue, alpha), alpha))
        data = image.tobytes('raw', 'BGRA')
        c.memmove(pixels, data, len(data))
        # A 32-bit icon uses its alpha channel; a zero AND mask preserves its colours.
        stride = ((size+15)//16)*2
        zero_mask = c.create_string_buffer(stride*size)
        mask = gdi.CreateBitmap(size, size, 1, 1, zero_mask)
        if not mask:
            raise c.WinError(c.get_last_error())
        handle = user.CreateIconIndirect(c.byref(ICONINFO(True, 0, 0, mask, color)))
        if not handle:
            raise c.WinError(c.get_last_error())
        return handle
    finally:
        # CreateIconIndirect copies both bitmaps; ownership of the HICON remains separate.
        if mask:
            gdi.DeleteObject(mask)
        if color:
            gdi.DeleteObject(color)
        user.ReleaseDC(None, screen)


def destroy_hicon(handle):
    if handle:
        user = c.WinDLL('user32', use_last_error=True)
        user.DestroyIcon.argtypes = [w.HICON]
        return bool(user.DestroyIcon(handle))
    return True


def write_ico(path):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    render_g_icon(256).save(path, format='ICO', sizes=[(n, n) for n in (16, 20, 24, 32, 40, 48, 64, 128, 256)])


if __name__ == '__main__':
    import argparse
    parser = argparse.ArgumentParser(description='Generate the glass G application icon.')
    parser.add_argument('--output', type=Path, default=Path(__file__).with_name('assets')/'ghub.ico')
    write_ico(parser.parse_args().output)
