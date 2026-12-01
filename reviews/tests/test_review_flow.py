"""Đánh giá sản phẩm (SPEC_DANH_GIA_SAN_PHAM mục 9: RV01–RV24)."""

import io
import json
import shutil
import struct
import tempfile
import uuid
from datetime import timedelta
from decimal import Decimal
from io import StringIO
from pathlib import Path

from django.core.cache import cache
from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.management import call_command
from django.test import TestCase, override_settings
from django.utils import timezone
from PIL import Image

from cart.services import add_to_cart
from core.tests.factories import make_admin, make_customer, make_product
from orders.models import Order
from orders.services import CheckoutData, change_order_status, create_order
from products.models import Product
from reviews.models import Review, ReviewHelpful, ReviewMedia
from reviews.services import ReviewError, create_review, edit_review, moderate, recalculate_product_rating

S = Review.Status
AJAX = {'HTTP_X_REQUESTED_WITH': 'XMLHttpRequest'}
TMP_MEDIA = tempfile.mkdtemp(prefix='iparts-review-test-')


def jpeg(size=(1600, 1200), gps=False, name='anh.jpg') -> SimpleUploadedFile:
    img = Image.new('RGB', size, (200, 30, 30))
    buf = io.BytesIO()
    if gps:
        exif = img.getexif()
        exif[0x010F] = 'Apple'          # hãng máy
        exif[0x0110] = 'iPhone 15 Pro'  # đời máy
        exif[0x0112] = 1                # Orientation
        gps_ifd = exif.get_ifd(0x8825)
        gps_ifd[1] = 'N'
        gps_ifd[2] = (21.0, 1.0, 30.0)
        gps_ifd[3] = 'E'
        gps_ifd[4] = (105.0, 50.0, 10.0)
        img.save(buf, 'JPEG', exif=exif)
    else:
        img.save(buf, 'JPEG')
    return SimpleUploadedFile(name, buf.getvalue(), content_type='image/jpeg')


def mp4(seconds=10, pad=0, name='clip.mp4') -> SimpleUploadedFile:
    ftyp = struct.pack('>I4s4sI4s', 20, b'ftyp', b'isom', 512, b'isom')
    mvhd_body = bytes(4) + struct.pack('>IIII', 0, 0, 1000, int(seconds * 1000)) + bytes(80)
    mvhd = struct.pack('>I4s', 8 + len(mvhd_body), b'mvhd') + mvhd_body
    moov = struct.pack('>I4s', 8 + len(mvhd), b'moov') + mvhd
    mdat = struct.pack('>I4s', 8 + pad, b'mdat') + bytes(pad)
    return SimpleUploadedFile(name, ftyp + mdat + moov, content_type='video/mp4')


def checkout_data():
    return CheckoutData(recipient_name='Khách Test', recipient_phone='0889400470', recipient_email='k@example.com',
                        province_code='01', province_name='Thành phố Hà Nội', ward_code='00166',
                        ward_name='Phường Cầu Giấy', street_address='1 Xuân Thủy', payment_method='cod')


@override_settings(MEDIA_ROOT=TMP_MEDIA)
class ReviewBase(TestCase):
    @classmethod
    def tearDownClass(cls):
        super().tearDownClass()
        shutil.rmtree(TMP_MEDIA, ignore_errors=True)

    def setUp(self):
        cache.clear()
        self.addCleanup(cache.clear)
        self.admin = make_admin('qtdanhgia')
        self.customer = make_customer('khachdanhgia')
        self.customer.full_name = 'Sung A Chính'
        self.customer.save()
        self.product = make_product(name='Màn hình iPhone 13', sku='IP-LCD-13-RV', price=900000, stock=50)

    def delivered_item(self, user=None, deliver=True):
        user = user or self.customer
        add_to_cart(user, self.product.pk, 1)
        order = create_order(user, checkout_data(), str(uuid.uuid4()))
        if deliver:
            for st in ('confirmed', 'preparing', 'shipping', 'delivered'):
                order = change_order_status(order, st, self.admin)
        return order.items.get()

    def review(self, rating=5, content='Màn hình đẹp, lắp vừa khít, cảm ứng nhạy.', user=None, **kw):
        user = user or self.customer
        return create_review(user, self.delivered_item(user).pk, rating, content, **kw)

    def product_db(self):
        return Product.objects.get(pk=self.product.pk)

    def post_review(self, item, rating=5, content='Rất tốt, đúng mô tả, giao nhanh.', **files):
        data = {'order_item_id': item.pk, 'rating': rating, 'content': content}
        data.update(files)
        return self.client.post('/danh-gia/viet/', data, **AJAX)


class PermissionTests(ReviewBase):
    def test_rv01_gui_danh_gia_hop_le_cho_duyet(self):
        self.client.force_login(self.customer)
        item = self.delivered_item()
        r = self.post_review(item)
        self.assertEqual(r.status_code, 200)
        self.assertIn('Đánh giá đang chờ shop duyệt', r.json()['message'])
        review = Review.objects.get(order_item=item)
        self.assertEqual(review.status, S.PENDING)
        self.assertEqual(self.product_db().rating_count, 0)
        page = self.client.get(self.product.get_absolute_url())
        self.assertNotContains(page, 'Rất tốt, đúng mô tả')
        self.assertContains(page, 'Chưa có đánh giá')

    def test_rv02_chua_giao_nguoi_khac_admin_bi_tu_choi(self):
        not_delivered = self.delivered_item(deliver=False)
        with self.assertRaises(ReviewError):
            create_review(self.customer, not_delivered.pk, 5, 'Nội dung hợp lệ đủ dài')
        other = make_customer('nguoikhac')
        theirs = self.delivered_item(user=other)
        self.client.force_login(self.customer)
        r = self.post_review(theirs)
        self.assertEqual(r.status_code, 400)
        r = self.post_review(not_delivered)
        self.assertEqual(r.status_code, 400)
        self.client.force_login(self.admin)
        mine = self.delivered_item()
        r = self.post_review(mine)
        self.assertEqual(r.status_code, 403)
        self.assertFalse(Review.objects.exists())

    def test_rv03_danh_gia_lan_2_cung_order_item(self):
        item = self.delivered_item()
        create_review(self.customer, item.pk, 5, 'Lần đầu đánh giá ok')
        with self.assertRaises(ReviewError):
            create_review(self.customer, item.pk, 4, 'Lần hai đánh giá nữa')
        self.assertEqual(Review.objects.count(), 1)

    def test_rv04_qua_30_ngay(self):
        item = self.delivered_item()
        Order.objects.filter(pk=item.order_id).update(delivered_at=timezone.now() - timedelta(days=31))
        with self.assertRaises(ReviewError) as ctx:
            create_review(self.customer, item.pk, 5, 'Đánh giá muộn quá rồi')
        self.assertIn('hết hạn', ctx.exception.message)
        self.client.force_login(self.customer)
        page = self.client.get(item.order.get_absolute_url())
        self.assertContains(page, 'Đã hết hạn đánh giá')
        self.assertNotContains(page, f'data-review-item="{item.pk}"')


class RatingTests(ReviewBase):
    def test_rv05_duyet_hien_va_cap_nhat_diem(self):
        review = self.review(4)
        self.client.force_login(self.admin)
        r = self.client.post('/quan-tri/danh-gia/thao-tac/', json.dumps({'action': 'approve', 'ids': [review.pk]}),
                             content_type='application/json', **AJAX)
        self.assertEqual(r.status_code, 200)
        p = self.product_db()
        self.assertEqual((p.rating_count, p.rating_avg, p.rating_4), (1, Decimal('4.00'), 1))
        review.refresh_from_db()
        self.assertEqual((review.status, review.moderated_by), (S.APPROVED, self.admin))
        self.assertContains(self.client.get(self.product.get_absolute_url()), 'Màn hình đẹp, lắp vừa khít')

    def make_five(self):
        reviews = [self.review(n, user=make_customer(f'k{i}')) for i, n in enumerate([5, 5, 5, 4, 2])]
        moderate([r.pk for r in reviews], S.APPROVED, self.admin)
        return reviews

    def test_rv06_trung_binh_4_20(self):
        self.make_five()
        p = self.product_db()
        self.assertEqual(p.rating_avg, Decimal('4.20'))
        self.assertEqual([p.rating_5, p.rating_4, p.rating_3, p.rating_2, p.rating_1], [3, 1, 0, 1, 0])
        html = self.client.get(self.product.get_absolute_url()).content.decode()
        self.assertIn('4,2', html)
        self.assertIn('data-star-fill="20"', html)  # sao thứ 5 tô 20%
        self.assertIn('Dựa trên 5 đánh giá', html)

    def test_rv07_an_danh_gia_2_sao(self):
        reviews = self.make_five()
        with self.assertRaises(ReviewError):  # ẩn bắt buộc lý do
            moderate([reviews[-1].pk], S.HIDDEN, self.admin, '')
        moderate([reviews[-1].pk], S.HIDDEN, self.admin, 'Spam / quảng cáo')
        p = self.product_db()
        self.assertEqual((p.rating_avg, p.rating_count), (Decimal('4.75'), 4))
        moderate([reviews[-1].pk], S.APPROVED, self.admin)  # hiện lại
        self.assertEqual(self.product_db().rating_avg, Decimal('4.20'))

    def test_rv08_tu_choi_bat_buoc_ly_do(self):
        review = self.review(1)
        self.client.force_login(self.admin)
        url = '/quan-tri/danh-gia/thao-tac/'
        r = self.client.post(url, json.dumps({'action': 'reject', 'ids': [review.pk]}), content_type='application/json', **AJAX)
        self.assertEqual(r.status_code, 400)
        r = self.client.post(url, json.dumps({'action': 'reject', 'ids': [review.pk], 'reason': 'Khác', 'reason_other': ''}),
                             content_type='application/json', **AJAX)
        self.assertEqual(r.status_code, 400)
        r = self.client.post(url, json.dumps({'action': 'reject', 'ids': [review.pk], 'reason': 'Spam / quảng cáo'}),
                             content_type='application/json', **AJAX)
        self.assertEqual(r.status_code, 200)
        review.refresh_from_db()
        self.assertEqual((review.status, review.reject_reason), (S.REJECTED, 'Spam / quảng cáo'))
        self.client.force_login(self.customer)
        page = self.client.get('/tai-khoan/danh-gia/?tab=da-viet')
        self.assertContains(page, 'Bị từ chối')
        self.assertContains(page, 'Spam / quảng cáo')

    def test_rv09_duyet_hang_loat_tinh_diem_mot_lan(self):
        reviews = [self.review(n, user=make_customer(f'b{i}')) for i, n in enumerate([5, 4, 4, 3, 5])]
        from unittest import mock

        import reviews.services as svc
        with mock.patch.object(svc, 'recalculate_product_rating', wraps=svc.recalculate_product_rating) as spy:
            done, failed = moderate([r.pk for r in reviews], S.APPROVED, self.admin)
        self.assertEqual((len(done), failed), (5, []))
        self.assertEqual(spy.call_count, 1)
        p = self.product_db()
        self.assertEqual((p.rating_count, p.rating_avg), (5, Decimal('4.20')))

    def test_rv22_recalc_ratings_sau_khi_sua_tay(self):
        self.make_five()
        Product.objects.filter(pk=self.product.pk).update(rating_avg=Decimal('1.00'), rating_count=99, rating_5=0)
        call_command('recalc_ratings', stdout=StringIO())
        p = self.product_db()
        self.assertEqual((p.rating_avg, p.rating_count, p.rating_5), (Decimal('4.20'), 5, 3))


class MediaTests(ReviewBase):
    def test_rv10_file_khong_hop_le(self):
        self.client.force_login(self.customer)
        item = self.delivered_item()
        big = SimpleUploadedFile('to.jpg', b'\xff\xd8' + bytes(6 * 1024 * 1024), content_type='image/jpeg')
        cases = [
            ({'images': [big]}, 'tối đa 5 MB'),
            ({'images': [SimpleUploadedFile('virus.jpg', b'MZ\x90\x00' + bytes(2000), content_type='image/jpeg')]},
             'không phải ảnh hợp lệ'),
            ({'images': [jpeg(size=(50, 50), name=f'a{i}.jpg') for i in range(6)]}, 'Tối đa 5 ảnh'),
            ({'videos': [mp4(10, pad=25 * 1024 * 1024)]}, 'Tối đa 20 MB'),
            ({'videos': [mp4(45)]}, 'tối đa 30 giây'),
            ({'videos': [SimpleUploadedFile('a.mp4', b'not a video' * 100, content_type='video/mp4')]},
             'không phải video hợp lệ'),
        ]
        for files, message in cases:
            r = self.post_review(item, **files)
            self.assertEqual(r.status_code, 400, message)
            self.assertIn(message.lower(), r.json()['message'].lower())
        self.assertFalse(Review.objects.exists())
        self.assertFalse(ReviewMedia.objects.exists())

    def test_rv11_anh_xoa_exif_va_thu_nho(self):
        src = jpeg(size=(3000, 2000), gps=True)
        self.assertIn(0x8825, Image.open(io.BytesIO(src.read())).getexif())  # ảnh gốc có GPS
        src.seek(0)
        review = self.review(images=[src])
        media = review.media.get()
        with Image.open(media.file.path) as saved:
            self.assertLessEqual(max(saved.size), 1280)
            self.assertEqual(len(saved.getexif()), 0)
            self.assertNotIn('exif', saved.info)
        self.assertTrue(media.thumbnail)
        with Image.open(media.thumbnail.path) as thumb:
            self.assertLessEqual(max(thumb.size), 300)
        self.assertNotIn('anh', Path(media.file.name).name)  # tên file ngẫu nhiên
        self.assertTrue(media.file.name.startswith('reviews/'))

    def test_rv12_khong_co_media_van_thanh_cong(self):
        self.client.force_login(self.customer)
        r = self.post_review(self.delivered_item())
        self.assertEqual(r.status_code, 200)
        self.assertEqual(Review.objects.get().media.count(), 0)

    def test_chi_chon_sao_hoac_sao_kem_anh_khong_can_binh_luan(self):
        self.client.force_login(self.customer)
        r = self.post_review(self.delivered_item(), rating=4, content='')  # chỉ chọn sao
        self.assertEqual(r.status_code, 200)
        r = self.post_review(self.delivered_item(), rating=5, content='ok', images=[jpeg(size=(300, 300))])  # ngắn + ảnh
        self.assertEqual(r.status_code, 200)
        r = self.post_review(self.delivered_item(), rating=0, content='không chọn sao')  # sao vẫn bắt buộc
        self.assertEqual(r.status_code, 400)
        r = self.post_review(self.delivered_item(), rating=3, content='x' * 1001)
        self.assertEqual(r.status_code, 400)
        reviews = list(Review.objects.order_by('pk'))
        self.assertEqual([(rv.rating, rv.content, rv.media.count()) for rv in reviews], [(4, '', 0), (5, 'ok', 1)])
        moderate([rv.pk for rv in reviews], S.APPROVED, self.admin)
        self.assertEqual(self.product_db().rating_avg, Decimal('4.50'))
        self.assertEqual(self.client.get(self.product.get_absolute_url()).status_code, 200)

    def test_video_hop_le_duoc_luu(self):
        review = self.review(videos=[mp4(12)])
        media = review.media.get()
        self.assertEqual((media.media_type, round(media.duration)), ('video', 12))
        self.assertTrue(media.file.name.startswith('reviews/videos/'))


class CustomerActionTests(ReviewBase):
    def test_rv13_sua_quay_ve_cho_duyet(self):
        review = self.review(5)
        moderate([review.pk], S.APPROVED, self.admin)
        self.assertEqual(self.product_db().rating_count, 1)
        self.client.force_login(self.customer)
        r = self.client.post(f'/danh-gia/{review.pk}/sua/', {'rating': 3, 'content': 'Dùng một thời gian thấy hơi ám.'}, **AJAX)
        self.assertEqual(r.status_code, 200)
        review.refresh_from_db()
        self.assertEqual((review.status, review.rating, review.edit_count), (S.PENDING, 3, 1))
        p = self.product_db()
        self.assertEqual((p.rating_count, p.rating_avg), (0, Decimal('0')))
        self.assertNotContains(self.client.get(self.product.get_absolute_url()), 'hơi ám')
        moderate([review.pk], S.APPROVED, self.admin)
        p = self.product_db()
        self.assertEqual((p.rating_count, p.rating_avg, p.rating_3), (1, Decimal('3.00'), 1))

    def test_rv14_sua_lan_2_hoac_qua_7_ngay(self):
        review = self.review(5)
        edit_review(self.customer, review, 4, 'Sửa lần thứ nhất nhé')
        with self.assertRaises(ReviewError):
            edit_review(self.customer, review, 3, 'Sửa lần thứ hai không được')
        other = self.review(5, user=make_customer('cu7ngay'))
        Review.objects.filter(pk=other.pk).update(created_at=timezone.now() - timedelta(days=8))
        other.refresh_from_db()
        with self.assertRaises(ReviewError):
            edit_review(other.user, other, 4, 'Quá 7 ngày rồi mới sửa')

    def test_rv15_xoa_danh_gia_xoa_file(self):
        review = self.review(5, images=[jpeg()], videos=[mp4(5)])
        moderate([review.pk], S.APPROVED, self.admin)
        paths = [Path(m.file.path) for m in review.media.all()] + [Path(m.thumbnail.path) for m in review.media.all() if m.thumbnail]
        self.assertTrue(all(p.exists() for p in paths))
        self.client.force_login(self.customer)
        self.client.post(f'/danh-gia/{review.pk}/xoa/')
        self.assertFalse(Review.objects.filter(pk=review.pk).exists())
        self.assertFalse(any(p.exists() for p in paths))
        self.assertEqual(self.product_db().rating_count, 0)

    def test_rv16_huu_ich_bam_lai_de_bo(self):
        review = self.review(5)
        moderate([review.pk], S.APPROVED, self.admin)
        voter = make_customer('nguoidoc')
        self.client.force_login(voter)
        url = f'/danh-gia/{review.pk}/huu-ich/'
        self.assertEqual(self.client.post(url, **AJAX).json()['data'], {'voted': True, 'count': 1})
        self.assertEqual(self.client.post(url, **AJAX).json()['data'], {'voted': False, 'count': 0})
        self.client.force_login(self.customer)  # tự bấm cho mình
        self.assertEqual(self.client.post(url, **AJAX).status_code, 400)
        self.client.logout()
        self.assertEqual(self.client.post(url, **AJAX).status_code, 401)
        self.assertEqual(ReviewHelpful.objects.count(), 0)

    def test_rv17_admin_tra_loi(self):
        review = self.review(5)
        moderate([review.pk], S.APPROVED, self.admin)
        self.client.force_login(self.admin)
        r = self.client.post(f'/quan-tri/danh-gia/{review.pk}/tra-loi/', {'reply': 'Cảm ơn anh đã ủng hộ shop!'}, **AJAX)
        self.assertEqual(r.status_code, 200)
        page = self.client.get(self.product.get_absolute_url())
        self.assertContains(page, 'Phản hồi từ iParts Store')
        self.assertContains(page, 'Cảm ơn anh đã ủng hộ shop!')

    def test_rv18_loc_va_sap_xep(self):
        r1 = self.review(1, 'Hàng lỗi điểm chết ngay khi lắp', user=make_customer('a1'))
        r5 = self.review(5, 'Rất đẹp, kèm ảnh thực tế', user=make_customer('a2'), images=[jpeg(size=(100, 100))])
        r4 = self.review(4, 'Ổn trong tầm giá nha', user=make_customer('a3'))
        moderate([r1.pk, r5.pk, r4.pk], S.APPROVED, self.admin)
        Review.objects.filter(pk=r4.pk).update(helpful_count=7)
        api = f'/danh-gia/san-pham/{self.product.pk}/'
        d = self.client.get(api + '?sao=1').json()['data']
        self.assertEqual(d['count'], 1)
        self.assertIn('Hàng lỗi điểm chết', d['html'])
        d = self.client.get(api + '?media=1').json()['data']
        self.assertEqual(d['count'], 1)
        self.assertIn('kèm ảnh thực tế', d['html'])
        self.assertEqual(d['counts']['media'], 1)
        self.assertEqual((d['counts']['all'], d['counts']['1'], d['counts']['5']), (3, 1, 1))
        d = self.client.get(api + '?sort=helpful').json()['data']
        self.assertLess(d['html'].index('Ổn trong tầm giá'), d['html'].index('Hàng lỗi'))
        d = self.client.get(api + '?sort=low').json()['data']
        self.assertLess(d['html'].index('Hàng lỗi'), d['html'].index('Rất đẹp'))

    def test_rv19_chua_co_danh_gia(self):
        page = self.client.get(self.product.get_absolute_url())
        self.assertContains(page, 'Chưa có đánh giá')
        listing = self.client.get('/san-pham/')
        card_html = listing.content.decode()
        self.assertIn(self.product.name, card_html)
        self.assertNotIn('trên 5 sao', card_html.split(self.product.name)[1][:1500])

    def test_rv20_khong_lo_danh_gia_chua_duyet(self):
        self.review(5, 'Nội dung bí mật chưa duyệt')
        d = self.client.get(f'/danh-gia/san-pham/{self.product.pk}/').json()['data']
        self.assertNotIn('bí mật', d['html'])
        self.assertNotContains(self.client.get(self.product.get_absolute_url()), 'bí mật')
        review = Review.objects.get()
        self.client.force_login(make_customer('tomo'))
        self.assertEqual(self.client.post(f'/danh-gia/{review.pk}/huu-ich/', **AJAX).status_code, 404)
        self.assertEqual(self.client.post(f'/danh-gia/{review.pk}/sua/', {'rating': 1, 'content': 'phá phách nè bạn'}).status_code, 404)
        self.assertEqual(self.client.post(f'/danh-gia/{review.pk}/xoa/').status_code, 404)
        self.assertTrue(Review.objects.filter(pk=review.pk).exists())

    def test_rv21_khach_khong_vao_admin(self):
        self.client.force_login(self.customer)
        for url in ('/quan-tri/danh-gia/', '/quan-tri/danh-gia/tat-ca/'):
            self.assertIn(self.client.get(url).status_code, (302, 403))
        r = self.client.post('/quan-tri/danh-gia/thao-tac/', json.dumps({'action': 'approve', 'ids': [1]}),
                             content_type='application/json')
        self.assertIn(r.status_code, (302, 403))

    def test_rv23_noi_dung_script_bi_escape(self):
        review = self.review(5, '<script>alert("xss")</script> hàng tốt')
        moderate([review.pk], S.APPROVED, self.admin)
        html = self.client.get(self.product.get_absolute_url()).content.decode()
        self.assertNotIn('<script>alert("xss")', html)
        self.assertIn('&lt;script&gt;alert(', html)

    def test_trang_duyet_va_badge(self):
        review = self.review(4, images=[jpeg(size=(200, 200))])
        self.client.force_login(self.admin)
        page = self.client.get('/quan-tri/danh-gia/')
        self.assertContains(page, 'Màn hình đẹp, lắp vừa khít')
        self.assertContains(page, 'data-lightbox-item')
        self.assertRegex(page.content.decode(), r'data-side-badge="reviews"[^>]*>1<')
        moderate([review.pk], S.APPROVED, self.admin)
        self.assertContains(self.client.get('/quan-tri/danh-gia/'), 'Không có đánh giá nào cần duyệt')
        self.assertContains(self.client.get('/quan-tri/danh-gia/tat-ca/?status=approved'), 'Màn hình đẹp')

    def test_ten_che_bot(self):
        review = self.review(5)
        moderate([review.pk], S.APPROVED, self.admin)
        page = self.client.get(self.product.get_absolute_url())
        self.assertContains(page, 'Chính S.')
        self.assertNotContains(page, self.customer.email)

    def test_recalculate_lam_tron_half_up(self):
        for i, n in enumerate([5, 4, 4]):  # 13/3 = 4.333 -> 4.33
            r = self.review(n, user=make_customer(f'r{i}'))
            moderate([r.pk], S.APPROVED, self.admin)
        self.assertEqual(recalculate_product_rating(self.product.pk).rating_avg, Decimal('4.33'))
