"""Test mục "Banner trang chủ" (SPEC_QUAN_LY_BANNER mục 8: BN01–BN11 + an toàn file)."""

import io
import shutil
import tempfile
from datetime import timedelta
from pathlib import Path
from unittest import mock

from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone
from PIL import Image

from core.models import Banner
from core.tests.factories import make_admin, make_customer

MP4_HEADER = b'\x00\x00\x00\x18ftypmp42\x00\x00\x00\x00mp42isom' + b'\x00' * 64


def image_upload(name='banner.jpg', size=(1920, 720), fmt='JPEG', content_type='image/jpeg'):
    buf = io.BytesIO()
    Image.new('RGB', size, (200, 30, 40)).save(buf, fmt)
    return SimpleUploadedFile(name, buf.getvalue(), content_type=content_type)


def video_upload(name='banner.mp4', data=MP4_HEADER, content_type='video/mp4'):
    return SimpleUploadedFile(name, data, content_type=content_type)


class BannerTestBase(TestCase):
    def setUp(self):
        self.media = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.media, ignore_errors=True)
        ctx = override_settings(MEDIA_ROOT=self.media)
        ctx.enable()
        self.addCleanup(ctx.disable)
        self.admin = make_admin()
        self.client.force_login(self.admin)

    def post_form(self, data, files=None, pk=None):
        url = reverse('dashboard:banner_edit', args=[pk]) if pk else reverse('dashboard:banner_add')
        payload = {'media_type': 'image', 'text_position': 'left', 'overlay': 'on', 'is_active': 'on', 'display_order': 0,
                   'title': '', 'subtitle': '', 'button_text': '', 'button_url': '', 'start_at': '', 'end_at': ''}
        payload.update(data)
        payload.update(files or {})
        with self.captureOnCommitCallbacks(execute=True):
            return self.client.post(url, payload)

    def home(self):
        self.client.logout()
        r = self.client.get(reverse('products:home'))
        self.client.force_login(self.admin)
        return r

    def make_banner(self, title, **kw):
        defaults = {'media_type': 'image', 'image': image_upload(f'{title}.jpg'), 'is_active': True}
        defaults.update(kw)
        return Banner.objects.create(title=title, **defaults)


class BannerPermissionTests(TestCase):
    def test_bn01_khach_va_customer_bi_chan(self):
        url = reverse('dashboard:banner_list')
        r = self.client.get(url)
        self.assertEqual(r.status_code, 302)
        self.assertIn(reverse('dashboard:login'), r['Location'])
        self.client.force_login(make_customer())
        for target in (url, reverse('dashboard:banner_add')):
            self.assertEqual(self.client.get(target).status_code, 403)
        self.assertEqual(Banner.objects.count(), 0)


class BannerCrudTests(BannerTestBase):
    def test_bn02_them_banner_anh_hien_o_trang_chu(self):
        r = self.post_form({'title': 'Thay pin – máy khỏe như mới', 'subtitle': 'Pin chuẩn', 'button_text': 'Xem pin',
                            'button_url': '/danh-muc/pin/'}, {'image': image_upload()})
        self.assertRedirects(r, reverse('dashboard:banner_list'))
        b = Banner.objects.get()
        self.assertTrue(b.image.name.startswith('banners/images/'))
        home = self.home()
        self.assertContains(home, 'Thay pin – máy khỏe như mới')
        self.assertContains(home, b.image.url)
        self.assertContains(home, 'href="/danh-muc/pin/"')

    def test_bn03_them_banner_video_tu_phat_khong_tieng(self):
        r = self.post_form({'media_type': 'video', 'title': 'Video'},
                           {'video': video_upload(), 'video_poster': image_upload('poster.jpg')})
        self.assertRedirects(r, reverse('dashboard:banner_list'))
        b = Banner.objects.get()
        self.assertTrue(b.video.name.startswith('banners/videos/'))
        html = self.home().content.decode()
        tag = html[html.index('<video', html.index('data-slider')):]
        tag = tag[:tag.index('>')]
        for attr in ('autoplay', 'muted', 'loop', 'playsinline', 'preload="metadata"', f'poster="{b.video_poster.url}"', b.video.url):
            self.assertIn(attr, tag)

    def test_bn04_file_qua_lon_hoac_gia_mao(self):
        import os
        noise = Image.frombytes('RGB', (1400, 1400), os.urandom(1400 * 1400 * 3))  # ảnh nhiễu: PNG thật > 5 MB
        buf = io.BytesIO()
        noise.save(buf, 'PNG')
        self.assertGreater(len(buf.getvalue()), 5 * 1024 * 1024)
        big = SimpleUploadedFile('big.png', buf.getvalue(), content_type='image/png')
        exe = SimpleUploadedFile('virus.jpg', b'MZ\x90\x00' + b'\x00' * 200, content_type='image/jpeg')
        gif = image_upload('anh.gif', (400, 150), 'GIF', 'image/gif')  # ảnh thật nhưng định dạng không cho phép
        # So khớp đúng câu lỗi riêng (không dùng chữ chung như "5 MB" vì nó có sẵn trong ghi chú của ô)
        for f, msg in ((big, 'Ảnh vượt quá 5 MB.'), (exe, 'không phải là hình ảnh hoặc đã bị hư hỏng'),
                       (gif, 'Ảnh chỉ nhận đuôi .jpg, .jpeg, .png, .webp.')):
            r = self.post_form({'title': 'x'}, {'image': f})
            self.assertEqual(r.status_code, 200)
            self.assertTrue(any(msg in e for e in r.context['form'].errors['image']), r.context['form'].errors['image'])
        # Video giả (.exe đổi đuôi .mp4), video quá 20 MB, sai đuôi
        fake = video_upload('clip.mp4', b'MZ\x90\x00' + b'\x00' * 200)
        huge = video_upload('clip.mp4', MP4_HEADER + b'0' * (20 * 1024 * 1024))
        avi = video_upload('clip.avi', MP4_HEADER, 'video/x-msvideo')
        for f, msg in ((fake, 'Nội dung file không phải video MP4/WebM hợp lệ.'),
                       (huge, 'Video vượt quá 20 MB. Hãy cắt ngắn 5–15 giây và bỏ tiếng.'),
                       (avi, 'Video chỉ nhận đuôi .mp4 hoặc .webm.')):
            r = self.post_form({'media_type': 'video'}, {'video': f})
            self.assertEqual(r.context['form'].errors['video'], [msg])
        self.assertEqual(Banner.objects.count(), 0)

    def test_bn05_chon_video_ma_khong_chon_file(self):
        r = self.post_form({'media_type': 'video', 'title': 'Thiếu file'})
        self.assertContains(r, 'Banner loại Video cần chọn file video.')
        r = self.post_form({'media_type': 'image', 'title': 'Thiếu ảnh'})
        self.assertContains(r, 'Banner loại Ảnh cần chọn ảnh.')
        self.assertEqual(Banner.objects.count(), 0)

    def test_bn06_tat_banner(self):
        b = self.make_banner('Banner tắt')
        self.assertContains(self.home(), 'Banner tắt')
        r = self.client.post(reverse('dashboard:toggle_field', args=['banner-active', b.pk]))
        self.assertFalse(r.json()['data']['value'])
        self.assertNotContains(self.home(), 'Banner tắt')

    def test_bn07_hen_gio(self):
        b = self.make_banner('Khuyến mãi Tết', start_at=timezone.now() + timedelta(hours=2),
                             end_at=timezone.now() + timedelta(days=3))
        self.assertNotContains(self.home(), 'Khuyến mãi Tết')
        self.assertEqual(b.state[0], 'scheduled')
        later = timezone.now() + timedelta(hours=3)
        with mock.patch('django.utils.timezone.now', return_value=later):
            self.assertContains(self.home(), 'Khuyến mãi Tết')
        Banner.objects.filter(pk=b.pk).update(end_at=timezone.now() - timedelta(minutes=1),
                                              start_at=timezone.now() - timedelta(days=1))
        self.assertNotContains(self.home(), 'Khuyến mãi Tết')
        self.assertEqual(Banner.objects.get(pk=b.pk).state[0], 'expired')
        r = self.post_form({'title': 'Sai giờ', 'start_at': '2026-12-10T10:00', 'end_at': '2026-12-09T10:00'},
                           {'image': image_upload()})
        self.assertContains(r, 'Thời gian kết thúc phải sau thời gian bắt đầu.')

    def test_bn08_keo_tha_doi_thu_tu(self):
        a, b, c = (self.make_banner(t, display_order=i) for i, t in enumerate(['Slide A', 'Slide B', 'Slide C']))
        html = self.home().content.decode()
        self.assertLess(html.index('Slide A'), html.index('Slide B'))
        r = self.client.post(reverse('dashboard:reorder', args=['banner']), {'ids': [c.pk, a.pk, b.pk]},
                             content_type='application/json')
        self.assertTrue(r.json()['ok'])
        html = self.home().content.decode()
        self.assertLess(html.index('Slide C'), html.index('Slide A'))
        self.assertLess(html.index('Slide A'), html.index('Slide B'))
        # Cách dự phòng: nhập số thứ tự
        r = self.client.post(reverse('dashboard:banner_set_order', args=[b.pk]), {'display_order': 0})
        self.assertTrue(r.json()['ok'])
        html = self.home().content.decode()
        self.assertLess(html.index('Slide B'), html.index('Slide C'))
        self.assertEqual(self.client.post(reverse('dashboard:banner_set_order', args=[b.pk]), {'display_order': 'x'}).status_code, 400)

    def test_bn09_xoa_banner_xoa_ca_file(self):
        self.post_form({'title': 'Sẽ xóa'}, {'image': image_upload(), 'image_mobile': image_upload('m.jpg', (1080, 1080))})
        b = Banner.objects.get()
        files = [Path(b.image.path), Path(b.image_mobile.path)]
        self.assertTrue(all(f.exists() for f in files))
        with self.captureOnCommitCallbacks(execute=True):
            r = self.client.post(reverse('dashboard:banner_delete', args=[b.pk]))
        self.assertRedirects(r, reverse('dashboard:banner_list'))
        self.assertFalse(Banner.objects.exists())
        self.assertFalse(any(f.exists() for f in files), 'File của banner phải bị xóa khỏi media')
        self.assertNotContains(self.home(), 'Sẽ xóa')

    def test_bn10_khong_co_banner(self):
        r = self.home()
        self.assertEqual(r.status_code, 200)
        self.assertNotContains(r, 'data-slider')
        Banner.objects.create(title='Đã tắt', media_type='image', image=image_upload(), is_active=False)
        self.assertNotContains(self.home(), 'data-slider')

    def test_bn11_anh_rieng_cho_dien_thoai(self):
        b = self.make_banner('Mobile', image_mobile=image_upload('mobile.jpg', (1080, 1350)))
        html = self.home().content.decode()
        self.assertIn(f'<source media="(max-width: 768px)" srcset="{b.image_mobile.url}">', html)
        self.make_banner('Slide 2')
        html = self.home().content.decode()
        self.assertIn('data-slider-prev', html)   # >= 2 banner: có mũi tên + chấm
        self.assertIn('loading="lazy"', html)     # slide sau slide đầu tải lười

    def test_mot_banner_an_cham_va_mui_ten(self):
        self.make_banner('Duy nhất')
        html = self.home().content.decode()
        self.assertNotIn('data-slider-dots', html)
        self.assertNotIn('data-slider-prev', html)


class BannerFileSafetyTests(BannerTestBase):
    def test_thay_file_moi_xoa_file_cu_giu_file_khi_khong_chon(self):
        self.post_form({'title': 'Đổi ảnh'}, {'image': image_upload('cu.jpg')})
        b = Banner.objects.get()
        old = Path(b.image.path)
        # Sửa mà không chọn file mới -> giữ file cũ
        self.post_form({'title': 'Đổi tiêu đề'}, pk=b.pk)
        b.refresh_from_db()
        self.assertEqual(Path(b.image.path), old)
        self.assertTrue(old.exists())
        # Chọn file mới -> file cũ bị xóa
        self.post_form({'title': 'Đổi ảnh'}, {'image': image_upload('moi.jpg')}, pk=b.pk)
        b.refresh_from_db()
        self.assertNotEqual(Path(b.image.path), old)
        self.assertFalse(old.exists())
        self.assertTrue(Path(b.image.path).exists())

    def test_khong_xoa_file_dang_dung_chung(self):
        shared = Banner.objects.create(title='A', media_type='video', video=video_upload())
        other = Banner.objects.create(title='B', media_type='video', video=shared.video.name)
        path = Path(shared.video.path)
        with self.captureOnCommitCallbacks(execute=True):
            shared.delete()
        self.assertTrue(path.exists(), 'Banner khác còn dùng file -> không được xóa')
        with self.captureOnCommitCallbacks(execute=True):
            other.delete()
        self.assertFalse(path.exists())

    def test_trang_danh_sach_va_canh_bao_ti_le(self):
        r = self.client.get(reverse('dashboard:banner_list'))
        self.assertContains(r, 'Chưa có banner nào')
        r = self.post_form({'title': 'Ảnh vuông'}, {'image': image_upload('vuong.jpg', (800, 800))})
        self.assertEqual(Banner.objects.count(), 1)  # lệch tỉ lệ: chỉ cảnh báo, vẫn lưu
        msgs = [str(m) for m in self.client.get(reverse('dashboard:banner_list')).context['messages']]
        self.assertTrue(any('Khuyến nghị 1920×720' in m for m in msgs))
        Banner.objects.create(title='Chờ', media_type='image', image=image_upload(),
                              start_at=timezone.now() + timedelta(days=1))
        r = self.client.get(reverse('dashboard:banner_list'))
        for label in ('Đang hiển thị', 'Chờ đến giờ'):
            self.assertContains(r, label)

    def test_seed_banners_khong_tao_trung(self):
        from django.core.management import call_command
        out = io.StringIO()
        with override_settings(MEDIA_ROOT=self.media):
            call_command('seed_banners', stdout=out)
            call_command('seed_banners', stdout=out)
        self.assertEqual(Banner.objects.count(), 3)
        self.assertTrue(all(b.is_video and b.video for b in Banner.objects.all()))
        self.assertEqual(Banner.objects.visible().count(), 3)
