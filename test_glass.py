import unittest

from glass import GlassRenderer, island_layout


class GlassTests(unittest.TestCase):
    def setUp(self):
        self.renderer = GlassRenderer()

    def test_compact_uses_transparent_corners_and_soft_alpha_edges(self):
        image = self.renderer.render(112, 68, 0, 'Desktop: Default', 'Live')
        self.assertEqual(image.mode, 'RGBA')
        self.assertEqual(image.size, (112, 68))
        self.assertEqual(image.getpixel((0, 0))[3], 0)
        self.assertGreater(image.getpixel((56, 23))[3], 220)
        # Supersampled circle edges have partial pixel coverage, not a hard region cutout.
        alpha = image.getchannel('A')
        self.assertTrue(any(0 < alpha.getpixel((x, 8)) < 180 for x in range(30, 82)))

    def test_expanded_and_intermediate_sizes_render_long_unicode_names(self):
        for width, height, progress in [(380, 122, 1), (220, 90, 0.4)]:
            with self.subTest(width=width):
                image = self.renderer.render(width, height, progress,
                    'League of Legends: بروفايل جديد طويل جدًا', 'Live from G HUB')
                self.assertEqual(image.size, (width, height))
                self.assertGreater(image.getchannel('A').getextrema()[1], 230)

    def test_g_keeps_same_size_and_center_when_panel_opens_or_clamps_to_edges(self):
        masks = []
        for width, height, progress, center in [(112, 68, 0, (56, 23)),
                (227, 91, 0.43, (114, 23)), (380, 122, 1, (190, 23)),
                (380, 122, 1, (23, 99)), (380, 122, 1, (357, 23))]:
            image = self.renderer.render(width, height, progress, 'Desktop: Default', 'Live',
                                         circle_center=center)
            # The only cyan ink is G. Check its visible pixels, not just layout coordinates.
            pixels = {(x-center[0], y-center[1])
                      for y in range(center[1]-14, center[1]+15)
                      for x in range(center[0]-14, center[0]+15)
                      if (lambda rgba: rgba[3] > 220 and rgba[2] > 220 and
                          rgba[1] > 170 and rgba[0] < 110)(image.getpixel((x, y)))}
            self.assertTrue(pixels)
            self.assertLessEqual(abs(min(y for x, y in pixels)+max(y for x, y in pixels)), 2)
            self.assertLessEqual(abs(min(x for x, y in pixels)+max(x for x, y in pixels)), 2)
            masks.append(pixels)
        for pixels in masks[1:]:
            # Blending against the changing glass can affect an antialiased edge pixel.
            self.assertGreater(len(pixels & masks[0])/len(pixels | masks[0]), 0.97)

    def test_long_profile_and_detail_do_not_paint_over_g_at_bottom_edge(self):
        for gx in (23, 190, 357):
            for gy in (23, 42, 55, 65, 77, 89, 90, 95, 99):
                with self.subTest(center=(gx, gy)):
                    clear = self.renderer.render(380, 122, 1, '', '', circle_center=(gx, gy))
                    filled = self.renderer.render(380, 122, 1,
                        'League of Legends: Long profile', 'Live from G HUB • read-only',
                        circle_center=(gx, gy))
                    circle_ink = (gx-18, gy-18, gx+18, gy+18)
                    self.assertEqual(clear.crop(circle_ink).tobytes(), filled.crop(circle_ink).tobytes())

    def test_dpi_uses_reported_stage_color_in_compact_and_expanded_text(self):
        for width, height, progress, center in [(112, 68, 0, (56, 23)),
                (380, 122, 1, (190, 23)), (380, 122, 1, (190, 77)),
                (380, 122, 1, (357, 99))]:
            with self.subTest(size=(width, height), center=center):
                color = (255, 255, 20)
                image = self.renderer.render(width, height, progress,
                    'League of Legends: A long profile', 'Live from G HUB',
                    circle_center=center, dpi_text='7700 DPI', dpi_color=color)
                self.assertTrue(any(r > 160 and g > 160 and b < 110 and a > 220
                                    for r,g,b,a in image.getdata()))
                clear = self.renderer.render(width, height, progress, '', '', circle_center=center)
                gx, gy = center
                # Neither the badge nor wrapped name can cover the persistent G.
                crop = (gx-18, gy-18, gx+18, gy+18)
                self.assertEqual(image.crop(crop).tobytes(), clear.crop(crop).tobytes())

    def test_larger_closed_caption_has_readable_ink_and_fixed_g(self):
        image = self.renderer.render(200, 80, 0, 'Desktop: Default', 'Live',
                                      dpi_text='6200 DPI', dpi_color=(40,255,220))
        ink = [(x,y) for y in range(50,74) for x in range(15,185)
               if (lambda p: min(p[:3]) > 220 and p[3] > 240)(image.getpixel((x,y)))]
        self.assertTrue(ink)
        self.assertGreaterEqual(max(y for x,y in ink)-min(y for x,y in ink), 8)
        self.assertGreater(image.getpixel((100,23))[3], 220)

    def test_info_and_update_controls_do_not_cover_the_g_at_screen_edges(self):
        for gx in (23, 140, 190, 240, 357):
            for gy in (23,77,99):
                center = (gx,gy)
                clear = self.renderer.render(380,122,1,'','',circle_center=center)
                full = self.renderer.render(380,122,1,'Desktop: Default','Live',
                    circle_center=center,update_text='Update',dpi_text='6200 DPI',dpi_color=(40,255,220))
                crop = (gx-18,gy-18,gx+18,gy+18)
                self.assertEqual(clear.crop(crop).tobytes(),full.crop(crop).tobytes())


if __name__ == '__main__':
    unittest.main()
