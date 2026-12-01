"""TÌM KIẾM THÔNG MINH (không dùng AI, chỉ Python thuần + Django ORM, chạy tốt trên SQLite).

Luồng xử lý một câu khách gõ:
    Lớp 1  normalize()  – chuẩn hoá: thường, bỏ dấu, tách chữ dính số, tách từ ghép.
    Lớp 2  expand()     – đổi viết tắt / từ đồng nghĩa theo từ điển ALIASES (sửa được ở đầu file).
    Lớp 3  correct()    – tự sửa chính tả bằng difflib so với "từ vựng" lấy từ dữ liệu web.
    Lớp 4  smart_search() – lọc theo nhiều mức nới lỏng + xếp hạng (dòng máy đúng lên đầu).

Dữ liệu tìm là Product.search_text (tạo bởi build_search_text), dạng " tu tu tu " (có dấu cách 2 đầu)
để so khớp TRỌN TỪ bằng LIKE: gõ "8" không dính "18", gõ "pin" không dính "pinia".
"""

import difflib
import re
from dataclasses import dataclass

from django.core.cache import cache
from django.db.models import Case, Exists, IntegerField, OuterRef, Q, QuerySet, Value, When

from core.utils import strip_accents

# =====================================================================================================
# TỪ ĐIỂN – admin/sinh viên có thể tự thêm từ viết tắt mới ở đây (khoá và giá trị đều viết thường, KHÔNG dấu)
# =====================================================================================================

# Từ ghép hay bị gõ dính (áp dụng ở Lớp 1, cho từng từ)
COMPOUNDS = {
    'promax': 'pro max', 'manhinh': 'man hinh', 'kinhlung': 'kinh lung', 'camsau': 'camera sau',
    'camtruoc': 'camera truoc', 'xsmax': 'xs max', 'dungluong': 'dung luong', 'zinboc': 'zin boc',
    'matlung': 'mat lung', 'chansac': 'chan sac', 'chinhhang': 'chinh hang',
}

# Viết tắt / đồng nghĩa (Lớp 2). Khoá có thể nhiều từ – cụm dài được so khớp trước.
ALIASES = {
    # iPhone
    'ip': 'iphone', 'iph': 'iphone', 'ipon': 'iphone', 'ipone': 'iphone', 'iphon': 'iphone', 'ifone': 'iphone',
    'aiphone': 'iphone', 'iphne': 'iphone', 'ipho': 'iphone',
    # Phiên bản máy
    'pm': 'pro max', 'prm': 'pro max', 'pmax': 'pro max', 'prmax': 'pro max', 'pro max': 'pro max',
    'mn': 'mini', 'xsm': 'xs max', 'xs max': 'xs max', 'x r': 'xr', 'x s': 'xs',
    # Loại linh kiện
    'mh': 'man hinh', 'man': 'man hinh', 'lcd': 'man hinh', 'oled': 'man hinh', 'screen': 'man hinh',
    'display': 'man hinh', 'man hinh': 'man hinh',
    'bat': 'pin', 'battery': 'pin', 'pinn': 'pin', 'bin': 'pin',
    'cam': 'camera', 'cmr': 'camera', 'camera': 'camera',
    'cs': 'camera sau', 'cam sau': 'camera sau', 'camera sau': 'camera sau', 'rear': 'camera sau',
    'ct': 'camera truoc', 'cam truoc': 'camera truoc', 'camera truoc': 'camera truoc', 'selfie': 'camera truoc',
    'front': 'camera truoc',
    'kl': 'kinh lung', 'lung': 'kinh lung', 'mat lung': 'kinh lung', 'kinh sau': 'kinh lung',
    'back glass': 'kinh lung', 'kinh lung': 'kinh lung',
    # Dung lượng pin
    'dl cao': 'dung luong cao', 'dung luong cao': 'dung luong cao', 'pin trau': 'pin dung luong cao',
    'sieu cao': 'dung luong cao',
}

# Nhóm đồng nghĩa: gõ 1 cụm trong nhóm thì khớp sản phẩm chứa BẤT KỲ cụm nào của nhóm.
SYNONYM_GROUPS = [
    ('zin', 'zin may', 'boc may', 'thao may', 'chinh hang', 'apple'),
    ('dung luong cao', 'sieu cao', 'cuc dai', 'cao'),
]

# "p" đứng ngay sau số đời máy: 8p -> 8 plus, 13p -> 13 pro
P_AS_PLUS = {'6', '7', '8', '14', '15', '16'}
P_AS_PRO = {'11', '12', '13', '17', '18'}

# Từ chỉ danh mục (dùng để xếp hạng: tên SP bắt đầu bằng từ khách gõ được ưu tiên)
CATEGORY_TERMS = ('kinh lung', 'camera sau', 'camera truoc', 'man hinh', 'camera', 'pin', 'chan sac', 'loa')

# Hiển thị lại câu đã chuẩn hoá cho đẹp (có dấu)
DISPLAY = {
    'man hinh': 'màn hình', 'kinh lung': 'kính lưng', 'camera truoc': 'camera trước', 'camera sau': 'camera sau',
    'dung luong cao': 'dung lượng cao', 'chinh hang': 'chính hãng', 'boc may': 'bóc máy', 'thao may': 'tháo máy',
    'chan sac': 'chân sạc', 'iphone': 'iPhone', 'pro': 'Pro', 'max': 'Max', 'plus': 'Plus', 'mini': 'mini',
    'xs': 'XS', 'xr': 'XR', 'x': 'X', 'se': 'SE', 'air': 'Air', 'den': 'đen', 'trang': 'trắng', 'do': 'đỏ',
    'vang': 'vàng', 'hong': 'hồng', 'bac': 'bạc', 'tim': 'tím',
}

MAX_CHARS, MAX_TOKENS = 100, 10
VOCAB_KEY = 'search_vocab_v1'
VOCAB_TTL = 600  # 10 phút
SKU_RE = re.compile(r'^[a-z]{2,4}-[a-z0-9]+(-[a-z0-9]+)*-?$', re.I)

_GROUP_OF = {phrase: grp for grp in SYNONYM_GROUPS for phrase in grp}
_ALIAS_MAX_WORDS = max(len(k.split()) for k in ALIASES)
_GROUP_MAX_WORDS = max(len(p.split()) for p in _GROUP_OF)


# =====================================================================================================
# LỚP 1 – CHUẨN HOÁ: "Màn hình IP13PM" -> "man hinh ip 13 pm"
# =====================================================================================================
def _plain(text: str) -> str:
    """Thường + bỏ dấu + đ->d, '+' -> ' plus ', ký tự lạ -> dấu cách, tách chữ dính số, tách từ ghép."""
    text = strip_accents(text or '').lower().replace('+', ' plus ')
    text = re.sub(r'[^a-z0-9]+', ' ', text)
    text = re.sub(r'([a-z])(\d)', r'\1 \2', text)        # ip13 -> ip 13
    text = re.sub(r'(\d)(?!e\b)([a-z])', r'\1 \2', text)  # 13pm -> 13 pm, nhưng 16e giữ nguyên
    return ' '.join(COMPOUNDS.get(w, w) for w in text.split())


def normalize(q: str) -> str:
    """Chuẩn hoá câu khách gõ (cắt tối đa 100 ký tự, 10 từ)."""
    return ' '.join(_plain((q or '')[:MAX_CHARS]).split()[:MAX_TOKENS])


# =====================================================================================================
# LỚP 2 – VIẾT TẮT / ĐỒNG NGHĨA: ["ip","13","pm"] -> ["iphone","13","pro","max"]
# =====================================================================================================
def _is_model_number(tok: str) -> bool:
    return bool(re.fullmatch(r'\d{1,2}e?|xs|xr|x|se|air', tok or ''))


def expand(tokens: list[str]) -> list[str]:
    out: list[str] = []
    i = 0
    while i < len(tokens):
        tok = tokens[i]
        prev = out[-1] if out else ''
        nxt = tokens[i + 1] if i + 1 < len(tokens) else ''
        # Quy tắc theo ngữ cảnh (không đổi bừa từ 1 chữ cái)
        if tok == 'p' and prev in P_AS_PLUS:
            out.append('plus'); i += 1; continue
        if tok == 'p' and prev in P_AS_PRO:
            out.append('pro'); i += 1; continue
        if tok == 'dt' and _is_model_number(nxt):
            out.append('iphone'); i += 1; continue
        # Cụm nhiều từ trước, rồi mới đến từ đơn
        for size in range(min(_ALIAS_MAX_WORDS, len(tokens) - i), 0, -1):
            phrase = ' '.join(tokens[i:i + size])
            if phrase in ALIASES:
                repl = ALIASES[phrase].split()
                out.extend(repl)
                i += size
                # "man hin" -> "man hinh" (không thành "man hinh hin"): bỏ từ gõ dở trùng phần đuôi vừa thêm
                if size == 1 and len(repl) > 1 and i < len(tokens) and repl[-1].startswith(tokens[i]):
                    i += 1
                break
        else:
            out.append(tok)
            i += 1
    # Bỏ từ lặp liền nhau ("kinh kinh lung" -> "kinh lung")
    return [t for k, t in enumerate(out) if k == 0 or t != out[k - 1]]


# =====================================================================================================
# LỚP 3 – SỬA CHÍNH TẢ bằng difflib: "pisn" -> "pisen", "camra" -> "camera"
# =====================================================================================================
def _vocab_data() -> dict:
    """Từ vựng + tên dòng iPhone (đã chuẩn hoá). Cache 10 phút, xoá khi dữ liệu đổi (xem signals_search.py)."""
    data = cache.get(VOCAB_KEY)
    if data is not None:
        return data
    from .models import Category, IPhoneModel, Product, ProductColor, ProductOption

    texts = list(Product.objects.filter(status=Product.Status.ACTIVE).values_list('name', flat=True))
    texts += list(ProductOption.objects.filter(is_active=True, product__status='active').values_list('name', flat=True).distinct())
    texts += list(ProductColor.objects.filter(is_active=True, product__status='active').values_list('name', flat=True).distinct())
    texts += list(Category.objects.filter(is_active=True).values_list('name', flat=True))
    models = list(IPhoneModel.objects.filter(is_active=True).values_list('name', 'slug'))
    texts += [m[0] for m in models]
    texts += list(ALIASES.values()) + [p for g in SYNONYM_GROUPS for p in g] + list(COMPOUNDS)
    words = set()
    for t in texts:
        words.update(w for w in strip_accents(t).lower().replace('+', ' ').split() if w.isalpha())
        words.update(w for w in _plain(t).split() if not w.isdigit())
    data = {'vocab': sorted(words), 'models': {_plain(n): (n, s) for n, s in models}}
    cache.set(VOCAB_KEY, data, VOCAB_TTL)
    return data


def clear_vocab_cache() -> None:
    cache.delete(VOCAB_KEY)


def correct(tokens: list[str], vocab=None) -> tuple[list[str], bool]:
    """Sửa từ không có trong từ vựng (≥ 3 ký tự, không phải số). Không bao giờ sửa số."""
    vocab = vocab if vocab is not None else _vocab_data()['vocab']
    vocab_set = set(vocab)
    out, changed = [], False
    for tok in tokens:
        if len(tok) >= 3 and not any(ch.isdigit() for ch in tok) and tok not in vocab_set:
            match = difflib.get_close_matches(tok, vocab, n=1, cutoff=0.75)
            if match:
                out.extend(_plain(match[0]).split())  # "promax" -> "pro max"
                changed = True
                continue
        out.append(tok)
    return out, changed


# =====================================================================================================
# LỚP 4 – TÌM + XẾP HẠNG
# =====================================================================================================
@dataclass
class SearchResult:
    queryset: QuerySet
    original: str        # khách gõ
    used: str            # câu đã dùng để tìm (sau chuẩn hoá/sửa)
    corrected: bool      # đã sửa chính tả / viết tắt khác đáng kể so với original
    relaxed: bool        # phải bỏ bớt từ mới ra kết quả
    model: object = None  # IPhoneModel nhận diện được (nếu có)

    @property
    def display(self) -> str:
        return display_text(self.used)


def _terms(tokens: list[str]) -> list[tuple[str, ...]]:
    """Gom token thành "điều kiện": mỗi điều kiện là 1 bộ cụm đồng nghĩa (khớp 1 trong các cụm là đạt)."""
    terms, i = [], 0
    while i < len(tokens):
        for size in range(min(_GROUP_MAX_WORDS, len(tokens) - i), 0, -1):
            phrase = ' '.join(tokens[i:i + size])
            if phrase in _GROUP_OF:
                terms.append(_GROUP_OF[phrase])
                i += size
                break
        else:
            terms.append((tokens[i],))
            i += 1
    return terms


def _term_q(term: tuple[str, ...], prefix: bool = False) -> Q:
    cond = Q()
    for phrase in term:
        cond |= Q(search_text__contains=f' {phrase}' if prefix else f' {phrase} ')
    return cond


def _and_q(terms) -> Q:
    """Mọi điều kiện phải khớp trọn từ; riêng từ CUỐI được khớp theo tiền tố (khách đang gõ dở)."""
    cond = Q()
    for k, term in enumerate(terms):
        cond &= _term_q(term, prefix=(k == len(terms) - 1 and len(term) == 1))
    return cond


MODEL_SUFFIXES = ('pro', 'plus', 'mini', 'max')


def _find_model(tokens: list[str]):
    """Tìm cụm dòng máy trong câu, vd [... "iphone","13","pro","max" ...] -> (IPhoneModel, vị trí đầu, vị trí cuối).

    "x"/"xs"/"xr"/"se"/"air" và số đời (6–18, 16e) được coi là tên máy khi đứng sau "iphone" hoặc đứng riêng.
    """
    models = _vocab_data()['models']
    for i, tok in enumerate(tokens):
        start = i
        j = i + 1 if tok == 'iphone' else i
        if j >= len(tokens) or not _is_model_number(tokens[j]):
            continue
        end = j + 1
        while end < len(tokens) and tokens[end] in MODEL_SUFFIXES:
            end += 1
        while end > j:  # thử cụm dài nhất trước: "13 pro max" -> "13 pro" -> "13"
            name = ' '.join(['iphone', *tokens[j:end]])
            if name in models:
                from .models import IPhoneModel
                return IPhoneModel.objects.filter(slug=models[name][1]).first(), start, end
            end -= 1
    return None, 0, 0


def detect_model(tokens: list[str]):
    return _find_model(tokens)[0]


def _build_terms(tokens: list[str]):
    """Điều kiện lọc. Cụm dòng máy được gộp thành 1 cụm từ " iphone 13 pro max " để số "12" trong
    "bảo hành 12 tháng" không khớp nhầm khi khách tìm "iPhone 12"."""
    model, start, end = _find_model(tokens)
    if model is None:
        return _terms(tokens), None
    phrase = _plain(model.name)
    return _terms(tokens[:start]) + [(phrase,)] + _terms(tokens[end:]), model


def _rank(qs, tokens, model, terms=None):
    """Chấm điểm bằng annotate (SQL) – không xếp hạng bằng Python."""
    from .models import Compatibility

    ann = {}
    if terms and len(terms) >= 3:
        ann['s_match'] = sum((Case(When(_term_q(t, prefix=(k == len(terms) - 1 and len(t) == 1)), then=Value(1)),
                                   default=Value(0), output_field=IntegerField()) for k, t in enumerate(terms)),
                             Value(0))
    else:
        ann['s_match'] = Value(0, output_field=IntegerField())
    if model is not None:
        compat = Compatibility.objects.filter(product=OuterRef('pk'), iphone_model=model,
                                              status=Compatibility.Status.VERIFIED)
        ann['s_model'] = Case(When(Exists(compat) & Q(name__iendswith=model.name), then=Value(0)),
                              When(Exists(compat), then=Value(1)), default=Value(2), output_field=IntegerField())
    else:
        ann['s_model'] = Value(0, output_field=IntegerField())
    text = ' '.join(tokens)
    cat = next((c for c in CATEGORY_TERMS if f' {c} ' in f' {text} '), None)
    if cat:
        ann['s_cat'] = Case(When(search_text__startswith=f' {cat} ', then=Value(0)), default=Value(1),
                            output_field=IntegerField())
    else:
        ann['s_cat'] = Value(0, output_field=IntegerField())
    return qs.annotate(**ann)


RELEVANCE_ORDER = ['-s_match', 's_model', 's_cat', '-sold_count', 'name']


def legacy_q(q: str) -> Q:
    """Tìm "chính xác" như cách cũ: bỏ dấu, mọi từ phải icontains, không sửa gì."""
    condition = Q()
    for word in strip_accents(q).lower().split():
        condition &= Q(search_text__icontains=word)
    return Q(name__icontains=q) | Q(sku__icontains=q) | condition


def smart_search(q: str, base_qs=None, exact: bool = False) -> SearchResult:
    from .selectors import public_products

    base = base_qs if base_qs is not None else public_products()
    raw = (q or '').strip()[:MAX_CHARS]
    if not raw:
        return SearchResult(_rank(base, [], None), '', '', False, False)

    # 1. Khách bấm "tìm chính xác"
    if exact:
        qs = _rank(base.filter(legacy_q(raw)), [], None)
        return SearchResult(qs, raw, raw, False, False)

    # SKU / mã linh kiện gõ đầy đủ -> tìm thẳng, không chuẩn hoá
    if ' ' not in raw and SKU_RE.match(raw):
        hits = base.filter(Q(sku__iexact=raw) | Q(part_code__iexact=raw))
        if not hits.exists():
            hits = base.filter(sku__istartswith=raw)
        if hits.exists():
            return SearchResult(_rank(hits, [], None), raw, raw.upper(), False, False)

    norm = normalize(raw)
    tokens = expand(norm.split())
    if not tokens:
        return SearchResult(_rank(base.none(), [], None), raw, '', False, False)

    # 2. Lớp 1 + 2, lọc AND
    candidates = [(tokens, False)]
    # 3. Lớp 1 + 2 + 3 (sửa chính tả rồi mở rộng lại: "promx" -> "promax" -> "pro max")
    fixed, changed = correct(tokens)
    if changed:
        candidates.append((expand(_plain(' '.join(fixed)).split()), True))
    for toks, _ in candidates:
        terms, model = _build_terms(toks)
        qs = base.filter(_and_q(terms))
        if qs.exists():
            used = ' '.join(toks)
            return SearchResult(_rank(qs, toks, model), raw, used, used != norm, False, model)

    # 4. Nới lỏng: ≥ 3 điều kiện thì cho thiếu 1, xếp theo số điều kiện khớp
    toks = candidates[-1][0]
    terms, model = _build_terms(toks)
    if len(terms) >= 3:
        qs = _rank(base, toks, model, terms).filter(s_match__gte=len(terms) - 1)
        if qs.exists():
            used = ' '.join(toks)
            return SearchResult(qs, raw, used, used != norm, True, model)

    # 5. Không có gì -> queryset rỗng (trang tự hiện khối gợi ý)
    return SearchResult(_rank(base.none(), [], None), raw, ' '.join(toks), False, False)


def query_q(q: str) -> Q:
    """Điều kiện lọc theo Lớp 1 + 2 (dùng cho search_filter / chatbot)."""
    return _and_q(_build_terms(expand(normalize(q).split()))[0])


def display_text(used: str) -> str:
    """'man hinh iphone 13 pro max' -> 'màn hình iPhone 13 Pro Max'."""
    words, out, i = used.split(), [], 0
    while i < len(words):
        two = ' '.join(words[i:i + 2])
        if two in DISPLAY:
            out.append(DISPLAY[two]); i += 2
        else:
            out.append(DISPLAY.get(words[i], words[i].upper() if re.fullmatch(r'\d{1,2}e', words[i]) else words[i]))
            i += 1
    return ' '.join(out)


def did_you_mean(q: str, limit: int = 3) -> list[str]:
    """Khi 0 kết quả: tên sản phẩm gần nhất với câu khách gõ (difflib)."""
    from .selectors import public_products

    norm = normalize(q)
    if not norm:
        return []
    names = list(public_products().values_list('name', flat=True))
    by_plain = {_plain(n): n for n in names}
    return [by_plain[m] for m in difflib.get_close_matches(norm, list(by_plain), n=limit, cutoff=0.45)]


# =====================================================================================================
# CHUỖI TÌM KIẾM CỦA SẢN PHẨM
# =====================================================================================================
def _model_abbrs(model_name: str) -> list[str]:
    """'iPhone 13 Pro Max' -> ['13pm', '13promax', 'ip13pm', '13prm']."""
    words = _plain(model_name).split()
    if len(words) < 2 or words[0] != 'iphone':
        return []
    base, suf = words[1], words[2:]
    if not suf:
        return [f'ip{base}']
    short = base + ''.join(w[0] for w in suf)
    forms = [short, base + ''.join(suf), f'ip{short}']
    if suf == ['pro', 'max']:
        forms.append(f'{base}prm')
    return forms


def build_search_text(product) -> str:
    """Tên, SKU, mã linh kiện, mô tả ngắn, danh mục (+cha), lựa chọn, màu, dòng iPhone tương thích + viết tắt."""
    parts = [product.name, product.sku, product.part_code, product.short_description]
    cat = getattr(product, 'category', None) if product.category_id else None
    if cat is not None:
        parts.append(cat.name)
        if cat.parent_id:
            parts.append(cat.parent.name)
    extra = []
    if product.pk:
        from .models import Compatibility

        parts += list(product.options.filter(is_active=True).values_list('name', flat=True))
        parts += list(product.colors.filter(is_active=True).values_list('name', flat=True))
        for name in product.compatibilities.filter(status=Compatibility.Status.VERIFIED).values_list(
                'iphone_model__name', flat=True):
            parts.append(name)
            extra += _model_abbrs(name)
    text = _plain(' '.join(p for p in parts if p))
    if extra:
        text += ' ' + ' '.join(extra)
    return f' {text} '


def refresh_search_text(product_id) -> None:
    """Cập nhật lại search_text không qua save() (tránh vòng lặp signal)."""
    from .models import Product

    product = Product.objects.select_related('category', 'category__parent').filter(pk=product_id).first()
    if product is not None:
        Product.objects.filter(pk=product_id).update(search_text=build_search_text(product))
