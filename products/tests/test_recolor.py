"""Test thuật toán nhuộm màu ảnh (products/recolor_core.py) – chỉ dùng Pillow, không đụng database/media."""

from django.test import SimpleTestCase
from PIL import Image, ImageDraw

from products.recolor_core import recolor


class RecolorCoreTests(SimpleTestCase):
    def _sample(self):
        """Ảnh 50×50 nền trắng, giữa có hình chữ nhật xám (giả lập kính lưng màu bạc chụp trên nền trắng)."""
        img = Image.new('RGB', (50, 50), (255, 255, 255))
        ImageDraw.Draw(img).rectangle((12, 10, 37, 39), fill=(170, 170, 170))
        return img

    def test_nhuom_do_vat_the_nga_do_nen_van_trang(self):
        out = recolor(self._sample(), '#C8102E').convert('RGB')
        r, g, b = out.getpixel((25, 25))
        self.assertGreater(r, g + 40, f'Pixel giữa phải ngả đỏ, nhận được {(r, g, b)}')
        self.assertGreater(r, b + 40, f'Pixel giữa phải ngả đỏ, nhận được {(r, g, b)}')
        for corner in ((0, 0), (49, 0), (0, 49), (49, 49)):
            self.assertEqual(out.getpixel(corner), (255, 255, 255), f'Góc {corner} phải giữ nền trắng')

    def test_giu_kich_thuoc_va_nen_trong_suot(self):
        img = Image.new('RGBA', (50, 50), (0, 0, 0, 0))
        ImageDraw.Draw(img).rectangle((12, 10, 37, 39), fill=(170, 170, 170, 255))
        out = recolor(img, '#2E5E3E')
        self.assertEqual(out.size, (50, 50))
        self.assertEqual(out.getpixel((0, 0))[3], 0, 'Nền trong suốt phải giữ trong suốt')
        r, g, b, a = out.getpixel((25, 25))
        self.assertEqual(a, 255)
        self.assertGreater(g, r, f'Pixel giữa phải ngả xanh lá, nhận được {(r, g, b)}')
