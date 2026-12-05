"""Truy vấn đọc cho sản phẩm: danh sách có lọc, tra cứu tương thích. Tránh N+1 bằng select/prefetch."""

from django.core.cache import cache
from django.db.models import Case, F, IntegerField, Prefetch, Q, Value, When
from django.db.models.functions import Coalesce
from django.utils import timezone

from core.utils import strip_accents, to_int

from .models import Category, Compatibility, IPhoneModel, Product, ProductImage
from .search import RELEVANCE_ORDER, query_q, smart_search

SORT_OPTIONS = {
    'newest': 'Mới nhất',
    'price_asc': 'Giá tăng dần',
    'price_desc': 'Giá giảm dần',
    'best_selling': 'Bán chạy',
    'rating': 'Đánh giá cao',
    'name': 'Tên A–Z',
    'discount': 'Giảm nhiều nhất',
}
RELEVANCE_LABEL = 'Phù hợp nhất'  # chỉ có khi đang tìm theo từ khóa


def with_card_data(qs):
    """Prefetch đủ dữ liệu cho Product Card (ảnh, model tương thích verified)."""
    return qs.select_related('category').prefetch_related(
        Prefetch('images', queryset=ProductImage.objects.order_by('-is_primary', 'display_order', 'id')),
        Prefetch('compatibilities', queryset=Compatibility.objects.filter(
            status=Compatibility.Status.VERIFIED, iphone_model__is_active=True).select_related('iphone_model')),
        'options',
    )


def public_products():
    """Sản phẩm khách được thấy: đang bán và danh mục đang hoạt động."""
    return Product.objects.filter(status=Product.Status.ACTIVE, category__is_active=True)


def annotate_effective_price(qs):
    now = timezone.now()
    # Giống Product.is_on_sale: có giá KM, NHỎ HƠN giá gốc (KM = giá gốc không tính là giảm) và còn trong thời gian KM
    on_sale = (Q(sale_price__isnull=False) & Q(sale_price__lt=F('price'))
               & (Q(sale_start__isnull=True) | Q(sale_start__lte=now))
               & (Q(sale_end__isnull=True) | Q(sale_end__gte=now)))
    return qs.annotate(
        eff_price=Case(When(on_sale, then='sale_price'), default='price', output_field=IntegerField()),
        on_sale_flag=Case(When(on_sale, then=Value(1)), default=Value(0), output_field=IntegerField()),
    )


def on_sale_products():
    return annotate_effective_price(public_products()).filter(on_sale_flag=1)


def search_filter(q: str) -> Q:
    """Điều kiện tìm theo từ khóa (giữ tên hàm cũ vì chatbot đang gọi).

    Áp dụng Lớp 1 + 2 của products/search.py: bỏ dấu, tách "ip13pm", hiểu viết tắt (ip, pm, mh, cs, kl...).
    Vẫn giữ điều kiện cũ (tên / SKU chứa nguyên câu) để không mất kết quả nào so với trước.
    """
    q = q.strip()
    return Q(name__icontains=q) | Q(sku__icontains=q) | Q(short_description__icontains=q) | query_q(q)


def filter_products(params, base_qs=None, default_sort=None):
    """Áp dụng bộ lọc từ tham số URL. Tham số không hợp lệ bị bỏ qua (không gây lỗi 500).

    Trả về (queryset, bộ lọc đang áp dụng, cách sắp xếp, SearchResult | None).
    """
    qs = annotate_effective_price(base_qs if base_qs is not None else public_products())
    applied = []
    search = None
    q = (params.get('q') or '').strip()[:100]
    if q:
        search = smart_search(q, base_qs=qs, exact=params.get('exact') == '1')
        qs = search.queryset
        applied.append(('q', q, f'Từ khóa: "{q}"'))
    categories = [c for c in params.getlist('category') if c]
    if categories:
        cats = list(Category.objects.filter(slug__in=categories, is_active=True))
        ids = set()
        for cat in cats:
            ids.update(cat.descendant_ids())
            applied.append(('category', cat.slug, cat.name))
        qs = qs.filter(category_id__in=ids)
    model_slug = params.get('model')
    if model_slug:
        iphone = IPhoneModel.objects.filter(slug=model_slug, is_active=True).first()
        if iphone:
            qs = qs.filter(compatibilities__iphone_model=iphone, compatibilities__status=Compatibility.Status.VERIFIED)
            applied.append(('model', iphone.slug, iphone.name))
    brands = [b for b in params.getlist('brand') if b]
    if brands:
        qs = qs.filter(brand__slug__in=brands)
        for brand in brands:
            applied.append(('brand', brand, f'Thương hiệu: {brand}'))
    qualities = [qv for qv in params.getlist('quality') if qv in Product.Quality.values]
    if qualities:
        qs = qs.filter(quality_grade__in=qualities)
        for qv in qualities:
            applied.append(('quality', qv, Product.Quality(qv).label))
    price_min = to_int(params.get('price_min'), minimum=0)
    price_max = to_int(params.get('price_max'), minimum=0)
    if price_min is not None:
        qs = qs.filter(eff_price__gte=price_min)
        applied.append(('price_min', None, f'Từ {price_min:,}₫'.replace(',', '.')))
    if price_max is not None:
        qs = qs.filter(eff_price__lte=price_max)
        applied.append(('price_max', None, f'Đến {price_max:,}₫'.replace(',', '.')))
    if params.get('in_stock') == '1':
        qs = qs.filter(stock_quantity__gt=0)
        applied.append(('in_stock', None, 'Còn hàng'))
    if params.get('on_sale') == '1':
        qs = qs.filter(on_sale_flag=1)
        applied.append(('on_sale', None, 'Đang giảm giá'))
    sort = params.get('sort') if params.get('sort') in SORT_OPTIONS else ('relevance' if search else (default_sort or 'newest'))
    if sort == 'discount':  # % giảm = (giá gốc - giá bán) / giá gốc, tính bằng phần vạn cho đủ chính xác
        qs = qs.annotate(discount_rank=Case(
            When(on_sale_flag=1, price__gt=0, then=(F('price') - F('eff_price')) * 10000 / F('price')),
            default=Value(0), output_field=IntegerField()))
    ordering = {
        'discount': ['-discount_rank', '-sold_count'],
        'relevance': RELEVANCE_ORDER,
        'newest': ['-created_at'], 'price_asc': ['eff_price'], 'price_desc': ['-eff_price'],
        'best_selling': ['-sold_count', '-created_at'], 'rating': ['-rating_avg', '-rating_count'], 'name': ['name'],
    }[sort]
    qs = qs.order_by(*ordering, 'id').distinct()
    return with_card_data(qs), applied, sort, search


def compatibility_lookup(iphone: IPhoneModel, category: Category | None = None):
    """Danh sách Compatibility verified cho một dòng iPhone (và danh mục, gồm cả danh mục con).

    Sắp xếp: còn hàng trước, sau đó chất lượng (chính hãng > OEM > thay thế), rồi giá.
    """
    qs = Compatibility.objects.filter(
        status=Compatibility.Status.VERIFIED, iphone_model=iphone,
        product__status=Product.Status.ACTIVE, product__category__is_active=True,
    )
    if category is not None:
        qs = qs.filter(product__category_id__in=category.descendant_ids())
    quality_rank = Case(
        When(product__quality_grade='original', then=Value(0)),
        When(product__quality_grade='oem', then=Value(1)),
        default=Value(2), output_field=IntegerField(),
    )
    in_stock_rank = Case(When(product__stock_quantity__gt=0, then=Value(0)), default=Value(1), output_field=IntegerField())
    return (qs.annotate(in_stock_rank=in_stock_rank, quality_rank=quality_rank,
                        price_rank=Coalesce('product__sale_price', 'product__price'))
            .order_by('in_stock_rank', 'quality_rank', 'price_rank')
            .select_related('product', 'product__category', 'product__brand', 'iphone_model')
            .prefetch_related('product__images'))


def iphone_models_grouped():
    groups: dict[int, dict] = {}
    for model in IPhoneModel.objects.filter(is_active=True).order_by('-series', 'display_order', 'name'):
        group = groups.setdefault(model.series, {'series': model.series, 'label': model.series_label, 'models': []})
        group['models'].append(model)
    return list(groups.values())


NAV_IPHONE_CACHE_KEY = 'nav:iphone-groups:v1'


def nav_iphone_groups():
    """Các đời iPhone cho bảng "Danh mục" trên thanh điều hướng điện thoại. Cache 1 giờ, xoá khi sửa IPhoneModel."""
    groups = cache.get(NAV_IPHONE_CACHE_KEY)
    if groups is None:
        groups = [{'label': g['label'], 'models': [{'name': m.name, 'slug': m.slug} for m in g['models']]}
                  for g in iphone_models_grouped()]
        cache.set(NAV_IPHONE_CACHE_KEY, groups, 3600)
    return groups


def product_compatibility_for(product: Product, iphone: IPhoneModel) -> tuple[str, str]:
    """Trả ('verified'|'incompatible'|'unknown', ghi chú). unverified coi như unknown với khách."""
    comp = Compatibility.objects.filter(product=product, iphone_model=iphone).first()
    if comp is None or comp.status == Compatibility.Status.UNVERIFIED:
        return 'unknown', ''
    return comp.status, comp.note
