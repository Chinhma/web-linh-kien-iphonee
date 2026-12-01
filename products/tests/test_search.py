"""Test TÌM KIẾM THÔNG MINH (products/search.py): chuẩn hoá, viết tắt, sửa chính tả, xếp hạng, giao diện."""

import json

from django.core.cache import cache
from django.db.models import Q
from django.test import SimpleTestCase, TestCase
from django.urls import reverse

from core.tests.factories import make_category, make_model, make_product, verify
from products.models import Category, Product, ProductColor, ProductOption
from products.search import build_search_text, correct, expand, normalize, smart_search
from products.selectors import RELEVANCE_ORDER, public_products, search_filter


# ---------------------------------------------------------------- unit test thuần (không cần DB)
class NormalizeTests(SimpleTestCase):
    def test_chuan_hoa(self):
        self.assertEqual(normalize('MÀN HÌNH iPhone 11'), 'man hinh iphone 11')
        self.assertEqual(normalize('ip13pm'), 'ip 13 pm')
        self.assertEqual(normalize('iphone11'), 'iphone 11')
        self.assertEqual(normalize('8+'), '8 plus')
        self.assertEqual(normalize('Đen'), 'den')
        self.assertEqual(normalize('iPhone 16e'), 'iphone 16e')   # 16e là tên máy, không tách
        self.assertEqual(normalize('promax'), 'pro max')
        self.assertEqual(normalize('kinhlung camsau'), 'kinh lung camera sau')
        self.assertEqual(normalize('<script>alert(1)</script>'), 'script alert 1 script')

    def test_gioi_han_do_dai(self):
        self.assertEqual(len(normalize('a ' * 300).split()), 10)
        self.assertLessEqual(len(normalize('x' * 300)), 100)


class ExpandTests(SimpleTestCase):
    def exp(self, q):
        return ' '.join(expand(normalize(q).split()))

    def test_viet_tat(self):
        self.assertEqual(self.exp('ip13pm'), 'iphone 13 pro max')
        self.assertEqual(self.exp('13 prm'), '13 pro max')
        self.assertEqual(self.exp('mh 11'), 'man hinh 11')
        self.assertEqual(self.exp('8p'), '8 plus')
        self.assertEqual(self.exp('14p'), '14 plus')
        self.assertEqual(self.exp('13p'), '13 pro')
        self.assertEqual(self.exp('cs 13'), 'camera sau 13')
        self.assertEqual(self.exp('kl 14 pro'), 'kinh lung 14 pro')
        self.assertEqual(self.exp('xsm pin'), 'xs max pin')
        self.assertEqual(self.exp('dt 11'), 'iphone 11')

    def test_khong_nhan_doi_tu(self):
        self.assertEqual(self.exp('man hinh 13'), 'man hinh 13')
        self.assertEqual(self.exp('kinh lung 13'), 'kinh lung 13')
        self.assertEqual(self.exp('man hin 13'), 'man hinh 13')

    def test_khong_doi_bua_1_chu_cai(self):
        self.assertEqual(self.exp('p'), 'p')
        self.assertEqual(self.exp('dt'), 'dt')


class CorrectTests(SimpleTestCase):
    VOCAB = sorted({'iphone', 'man', 'hinh', 'kinh', 'lung', 'pisen', 'camera', 'promax', 'pro', 'max', 'pin', 'gena'})

    def test_sua_chinh_ta(self):
        for wrong, right in [('iphon', ['iphone']), ('hin', ['hinh']), ('lun', ['lung']), ('pisn', ['pisen']),
                             ('camra', ['camera']), ('promx', ['pro', 'max'])]:
            fixed, changed = correct([wrong], self.VOCAB)
            self.assertEqual(fixed, right, wrong)
            self.assertTrue(changed)

    def test_khong_sua_so_va_tu_ngan(self):
        self.assertEqual(correct(['13', 'pm', 'pin'], self.VOCAB), (['13', 'pm', 'pin'], False))
        self.assertEqual(correct(['zzzzqqq'], self.VOCAB), (['zzzzqqq'], False))


# ---------------------------------------------------------------- tìm trên dữ liệu test
class SmartSearchTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cache.clear()
        scr = make_category('Màn hình', 'SCR')
        bat = make_category('Pin', 'BAT')
        cam = make_category('Camera', 'CAM')
        rcm = Category.objects.create(name='Camera sau', code='RCM', parent=cam)
        klg = make_category('Kính lưng', 'KLG')
        names = ['iPhone 8 Plus', 'iPhone XS Max', 'iPhone 11', 'iPhone 11 Pro', 'iPhone 13', 'iPhone 13 Pro',
                 'iPhone 13 Pro Max', 'iPhone 14 Pro', 'iPhone 14 Pro Max', 'iPhone 15 Pro Max', 'iPhone 18']
        cls.m = {n: make_model(n, series=10) for n in names}
        cls.p = {}
        n = 0

        def add(cat, code, model, opts=(), colors=(), sold=0):
            nonlocal n
            n += 1
            name = f'{cat.name} {model}'
            prod = make_product(name=name, sku=f'IP-{code}-{model.replace("iPhone ", "").replace(" ", "").upper()}-001',
                                category=cat, short_description='Bảo hành 12 tháng, 12 lựa chọn.', sold_count=sold)
            for k, o in enumerate(opts):
                ProductOption.objects.create(product=prod, name=o, price=100000 + k, is_default=(k == 0))
            for k, (c, hx) in enumerate(colors):
                ProductColor.objects.create(product=prod, name=c, hex_code=hx, is_default=(k == 0))
            verify(prod, cls.m[model])
            cls.p[name] = prod
            return prod

        screen_opts = ('Màn zin bóc máy', 'Màn GENA', 'Màn Pisen')
        pin_opts = ('Pisen chuẩn · 3110mAh', 'GENA siêu cao · 3500mAh', 'Chính hãng Apple')
        for model in ('iPhone 8 Plus', 'iPhone 11', 'iPhone 11 Pro', 'iPhone 13', 'iPhone 13 Pro Max', 'iPhone 18'):
            add(scr, 'SCR', model, screen_opts, sold=5)
        for model in ('iPhone 8 Plus', 'iPhone 11', 'iPhone 11 Pro', 'iPhone 15 Pro Max', 'iPhone XS Max'):
            add(bat, 'BAT', model, pin_opts, sold=50)  # bán chạy hơn màn hình -> kiểm tra xếp hạng dòng máy
        add(rcm, 'RCM', 'iPhone 13 Pro Max', ('Zin bóc máy', 'Chính hãng GENA'))
        add(klg, 'KLG', 'iPhone 14 Pro', ('Linh kiện loại 1',), [('Tím đậm', '#594F63'), ('Bạc', '#F1F2ED')])
        add(klg, 'KLG', 'iPhone 14 Pro Max', ('Linh kiện loại 1',), [('Tím đậm', '#594F63')])
        add(klg, 'KLG', 'iPhone 13 Pro Max', ('Linh kiện loại 1',),
            [('Than chì', '#54524F'), ('Bạc', '#F1F2ED'), ('Xanh Sierra', '#A7C1D9')], sold=99)

    def setUp(self):
        cache.clear()

    def first(self, q, **kw):
        r = smart_search(q, **kw)
        return r, r.queryset.order_by(*RELEVANCE_ORDER, 'id').first()

    def assertFirst(self, q, expected):
        r, first = self.first(q)
        self.assertIsNotNone(first, f'"{q}" không ra kết quả')
        self.assertEqual(first.name, expected, f'"{q}" -> {first.name}')
        return r

    # --- 18 trường hợp bắt buộc
    def test_01_ip13pm(self):
        r, first = self.first('ip13pm')
        self.assertTrue(first.name.endswith('iPhone 13 Pro Max'))
        self.assertTrue(all('13 Pro Max' in p.name for p in r.queryset))

    def test_02_go_sai_nhieu_cho(self):
        r = self.assertFirst('man hin iphon 13 pro max', 'Màn hình iPhone 13 Pro Max')
        self.assertTrue(r.corrected)
        self.assertEqual(r.display, 'màn hình iPhone 13 Pro Max')

    def test_03_viet_hoa_co_dau(self):
        self.assertFirst('MÀN HÌNH iPhone 11', 'Màn hình iPhone 11')

    def test_04_mh_11(self):
        self.assertFirst('mh 11', 'Màn hình iPhone 11')

    def test_05_pin_15prm(self):
        self.assertFirst('pin 15prm', 'Pin iPhone 15 Pro Max')

    def test_06_pin_pisen_11(self):
        self.assertFirst('pin pisen 11', 'Pin iPhone 11')

    def test_07_kinh_lun(self):
        r = self.assertFirst('kinh lun 14 pro', 'Kính lưng iPhone 14 Pro')
        self.assertTrue(r.corrected)

    def test_08_cam_sau_13pm(self):
        self.assertFirst('cam sau 13pm', 'Camera sau iPhone 13 Pro Max')

    def test_09_xsmax_pin(self):
        self.assertFirst('xsmax pin', 'Pin iPhone XS Max')

    def test_10_8_plus(self):
        for q in ('8+', '8p', 'ip 8 plus'):
            r, first = self.first(q)
            self.assertTrue(first.name.endswith('iPhone 8 Plus'), q)
            self.assertFalse(any('iPhone 18' in p.name for p in r.queryset), f'"{q}" không được khớp iPhone 18')

    def test_11_iphone_13_dung_truoc_13_pro_max(self):
        r = smart_search('iphone 13')
        names = [p.name for p in r.queryset.order_by(*RELEVANCE_ORDER, 'id')]
        self.assertEqual(names[0], 'Màn hình iPhone 13')
        self.assertLess(names.index('Màn hình iPhone 13'), names.index('Màn hình iPhone 13 Pro Max'))

    def test_12_13promax(self):
        for q in ('13promax', '13 prm'):
            r, first = self.first(q)
            self.assertTrue(first.name.endswith('iPhone 13 Pro Max'), q)

    def test_13_sku(self):
        sku = self.p['Màn hình iPhone 13 Pro Max'].sku
        r = self.assertFirst(sku, 'Màn hình iPhone 13 Pro Max')
        self.assertEqual(r.queryset.count(), 1)
        self.assertFirst(sku.lower(), 'Màn hình iPhone 13 Pro Max')

    def test_14_mau_sac(self):
        self.assertFirst('kinh lung 13 pro max xanh sierra', 'Kính lưng iPhone 13 Pro Max')

    def test_15_exact_khong_sua(self):
        r = smart_search('man hin 13', exact=True)
        self.assertFalse(r.corrected)
        self.assertEqual(r.used, 'man hin 13')

    def test_16_khong_co_ket_qua(self):
        r = smart_search('zzzzqqq')
        self.assertEqual(r.queryset.count(), 0)
        res = self.client.get(reverse('products:list'), {'q': 'zzzzqqq'})
        self.assertEqual(res.status_code, 200)
        self.assertContains(res, 'data-search-empty')
        self.assertContains(res, 'Tra cứu theo dòng iPhone')

    def test_17_chuoi_dai_va_ky_tu_dac_biet(self):
        for q in ('x' * 300, '<script>alert(1)</script>', '%%%_\'"', '+++'):
            res = self.client.get(reverse('products:list'), {'q': q})
            self.assertEqual(res.status_code, 200, q)
            res = self.client.get(reverse('products:api_search_suggest'), {'q': q})
            self.assertEqual(res.status_code, 200, q)
        res = self.client.get(reverse('products:list'), {'q': '<script>alert(1)</script>'})
        self.assertNotContains(res, '<script>alert(1)</script>')
        self.assertContains(res, '&lt;script&gt;')

    def test_18_search_filter_cu_van_chay(self):
        cond = search_filter('ip 13 pm')
        self.assertIsInstance(cond, Q)
        names = set(public_products().filter(cond).distinct().values_list('name', flat=True))
        self.assertIn('Màn hình iPhone 13 Pro Max', names)

    # --- bổ sung
    def test_nhom_dong_nghia_zin(self):
        r = smart_search('pin chinh hang 11')
        self.assertEqual(r.queryset.order_by(*RELEVANCE_ORDER, 'id').first().name, 'Pin iPhone 11')
        self.assertTrue(smart_search('man hinh zin 13').queryset.exists())

    def test_noi_long(self):
        r = smart_search('man hinh 13 pro max pisen hongco')
        self.assertTrue(r.relaxed)
        self.assertEqual(r.queryset.order_by(*RELEVANCE_ORDER, 'id').first().name, 'Màn hình iPhone 13 Pro Max')

    def test_search_text_tu_cap_nhat_khi_them_lua_chon(self):
        prod = self.p['Pin iPhone 11']
        ProductOption.objects.create(product=prod, name='Deji chuẩn', price=90000)
        prod.refresh_from_db()
        self.assertIn(' deji chuan ', prod.search_text)
        self.assertEqual(prod.search_text, build_search_text(prod))
        self.assertEqual(self.first('pin deji 11')[1].name, 'Pin iPhone 11')

    def test_trang_ket_qua_bao_da_sua(self):
        res = self.client.get(reverse('products:list'), {'q': 'man hin iphon 13 pro max'})
        self.assertContains(res, 'data-search-corrected')
        self.assertContains(res, 'màn hình iPhone 13 Pro Max')
        self.assertContains(res, 'exact=1')
        res = self.client.get(reverse('products:list'), {'q': 'man hin iphon 13 pro max', 'exact': '1'})
        self.assertNotContains(res, 'data-search-corrected')
        self.assertEqual(res.context['search'].corrected, False)

    def test_api_goi_y(self):
        res = self.client.get(reverse('products:api_search_suggest'), {'q': 'man hin ip13pm'})
        data = json.loads(res.content)['data']
        self.assertEqual(data['products'][0]['name'], 'Màn hình iPhone 13 Pro Max')
        self.assertEqual(data['corrected_query'], 'màn hình iPhone 13 Pro Max')
        self.assertLessEqual(len(data['categories']), 3)
        self.assertEqual(data['models'][0]['name'], 'iPhone 13 Pro Max')
        self.assertIn('/tra-cuu-tuong-thich/?model=', data['models'][0]['url'])
        res = self.client.get(reverse('products:api_search_suggest'), {'q': 'm'})
        self.assertEqual(json.loads(res.content)['data']['products'], [])

    def test_khong_ra_san_pham_ngung_kinh_doanh(self):
        Product.objects.filter(name='Pin iPhone 11').update(status=Product.Status.DISCONTINUED)
        self.assertFalse(smart_search('pin 11').queryset.filter(name='Pin iPhone 11').exists())
