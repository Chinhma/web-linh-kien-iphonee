"""Gọi Google Gemini qua thư viện google-genai với Function Calling.

Vòng xử lý: gửi hội thoại + khai báo tools -> mô hình yêu cầu gọi hàm -> backend thực thi (truy vấn DB thật)
-> trả kết quả cho mô hình -> mô hình viết câu trả lời dựa trên kết quả. Tối đa 4 vòng gọi công cụ.

Tăng tốc (gói free):
- Backend tra DB TRƯỚC (prefetched) và gửi kèm câu hỏi -> thường chỉ cần 1 lần gọi Gemini thay vì 2–4.
- Thử lần lượt các model miễn phí (settings.GEMINI_MODELS): model bị 429/404 tạm bỏ qua và chuyển model khác
  ngay, không chờ thử lại. Suy nghĩ (thinking) ở mức tối thiểu, giới hạn token trả lời.
- Mỗi lần gọi tối đa GEMINI_CALL_TIMEOUT_SECONDS, cả câu tối đa GEMINI_TOTAL_BUDGET_SECONDS; hết thời gian
  -> GeminiUnavailable để assistant trả lời bằng dữ liệu DB (chế độ cơ bản) thay vì treo cả phút.

Chống bịa:
- Câu hỏi loại A (force_tools=True): lượt đầu dùng tool_config mode ANY -> bắt buộc gọi tool.
- Sau khi có câu trả lời: mọi giá tiền phải khớp dữ liệu tool. Sai -> nhắc mô hình viết lại 1 lần;
  vẫn sai -> raise PriceMismatch để assistant trả lời bằng dữ liệu tool (không dùng chữ AI).
"""

import json
import logging
import time

from django.conf import settings
from django.core.cache import cache

from . import guard
from .tools import TOOL_DECLARATIONS, collect_product_ids, run_tool

logger = logging.getLogger('iparts')
MAX_TOOL_ROUNDS = 4
TEMPERATURE = 0.35

PRICE_WARNING = ('[CẢNH BÁO HỆ THỐNG – không phải tin nhắn của khách] Câu trả lời trước có giá tiền không khớp dữ liệu '
                 'công cụ: {prices}. Hãy viết lại câu trả lời, CHỈ dùng đúng giá có trong kết quả công cụ (gọi lại công cụ '
                 'nếu cần). Không tự ước lượng, không làm tròn giá. Không nhắc tới cảnh báo này.')


class GeminiUnavailable(Exception):
    """Lỗi tạm thời (timeout, mạng, quota, 5xx) -> chuyển sang chế độ dự phòng."""


class GeminiBlocked(Exception):
    """Nội dung bị chặn bởi bộ lọc an toàn."""


class PriceMismatch(Exception):
    """Mô hình vẫn đưa giá không khớp dữ liệu sau khi đã nhắc -> trả lời bằng dữ liệu tool."""

    def __init__(self, state: dict):
        super().__init__('price_mismatch')
        self.state = state


def is_configured() -> bool:
    return bool(settings.GEMINI_API_KEY)


def _client():
    from google import genai
    from google.genai import types

    timeout = min(settings.GEMINI_CALL_TIMEOUT_SECONDS, settings.GEMINI_TIMEOUT_SECONDS)
    return genai.Client(
        api_key=settings.GEMINI_API_KEY,
        http_options=types.HttpOptions(timeout=timeout * 1000),
    )


def model_chain() -> list[str]:
    """Danh sách model theo thứ tự ưu tiên, bỏ model đang bị tạm khóa (429/404)."""
    names = list(dict.fromkeys([*getattr(settings, 'GEMINI_MODELS', []), settings.GEMINI_MODEL]))
    names = [n for n in names if n]
    ready = [n for n in names if not cache.get(f'gemini-cooldown:{n}')]
    return ready or names[:1]  # Mọi model đều đang khóa -> vẫn thử model đầu


def _cooldown(model: str, seconds: int) -> None:
    cache.set(f'gemini-cooldown:{model}', True, seconds)


def _thinking_config(model: str):
    """Suy nghĩ tối thiểu để trả lời nhanh. Model/thư viện không hỗ trợ -> bỏ qua (None)."""
    from google.genai import types

    if cache.get(f'gemini-nothink:{model}'):
        return None
    try:
        if model.startswith('gemini-2.5'):
            return types.ThinkingConfig(thinking_budget=0)
        if model.startswith('gemini-'):
            for level in (settings.GEMINI_THINKING_LEVEL, 'low'):
                try:
                    return types.ThinkingConfig(thinking_level=level)
                except Exception:  # noqa: BLE001 – thư viện cũ chưa có mức này
                    continue
    except Exception:  # noqa: BLE001
        return None
    return None


def _config(system_prompt: str, mode: str, model: str | None = None, thinking: bool = True):
    """mode: ANY (bắt buộc gọi tool) | AUTO (tự quyết) | NONE (chỉ viết chữ, dùng dữ liệu đã có)."""
    from google.genai import types

    extra = {}
    thinking_config = _thinking_config(model or settings.GEMINI_MODEL) if thinking else None
    if thinking_config is not None:
        extra['thinking_config'] = thinking_config
    return types.GenerateContentConfig(
        system_instruction=system_prompt,
        temperature=TEMPERATURE,
        max_output_tokens=settings.GEMINI_MAX_OUTPUT_TOKENS,
        tools=[types.Tool(function_declarations=[types.FunctionDeclaration(**d) for d in TOOL_DECLARATIONS])],
        tool_config=types.ToolConfig(function_calling_config=types.FunctionCallingConfig(mode=mode)),
        automatic_function_calling=types.AutomaticFunctionCallingConfig(disable=True),
        **extra,
    )


def _call_model(client, contents, system_prompt: str, mode: str, deadline: float):
    """Gọi Gemini, tự chuyển model khi bị giới hạn. Không chờ thử lại cùng model (gói free hay bị 429)."""
    from google.genai import errors

    last = 'no_model'
    for model in model_chain():
        thinking = True
        for _ in range(2):  # Lần 2 chỉ dùng khi model không nhận cấu hình thinking
            if time.monotonic() >= deadline:
                raise GeminiUnavailable('deadline')
            try:
                return client.models.generate_content(
                    model=model, contents=contents, config=_config(system_prompt, mode, model, thinking))
            except errors.APIError as exc:
                code = getattr(exc, 'code', 0) or 0
                text = str(getattr(exc, 'message', '') or '').lower()
                logger.warning('Gemini %s APIError %s', model, code)  # Không log nội dung lỗi (có thể chứa key)
                last = str(code)
                if code == 400 and thinking and 'think' in text:
                    cache.set(f'gemini-nothink:{model}', True, 86400)
                    thinking = False
                    continue
                if code == 429:
                    _cooldown(model, 60)       # Hết lượt/phút của model này -> dùng model khác
                elif code in (403, 404):
                    _cooldown(model, 3600)     # Model không dùng được với key free
                elif code == 400:
                    _cooldown(model, 60)
                else:
                    _cooldown(model, 20)       # 5xx tạm thời
                break
            except Exception as exc:  # timeout / lỗi mạng
                logger.warning('Gemini %s lỗi kết nối: %s', model, type(exc).__name__)
                last = type(exc).__name__
                _cooldown(model, 20)
                if deadline - time.monotonic() < 6:  # Không đủ thời gian thử model khác
                    raise GeminiUnavailable(last)
                break
    raise GeminiUnavailable(last)


def _run_loop(client, system_prompt: str, contents: list, state: dict, user, force_tools: bool,
              deadline: float) -> str:
    """Vòng function calling tới khi mô hình trả lời bằng chữ. Hết vòng -> buộc trả lời bằng dữ liệu đã có."""
    from google.genai import types

    for round_no in range(MAX_TOOL_ROUNDS + 1):
        if round_no == MAX_TOOL_ROUNDS:
            mode = 'NONE'
        elif force_tools and not state['tool_calls']:
            mode = 'ANY'
        else:
            mode = 'AUTO'
        response = _call_model(client, contents, system_prompt, mode, deadline)
        candidate = response.candidates[0] if response.candidates else None
        finish = str(getattr(candidate, 'finish_reason', '') or '')
        if candidate is None or any(x in finish for x in ('SAFETY', 'PROHIBITED_CONTENT', 'BLOCKLIST')):
            raise GeminiBlocked()
        calls = response.function_calls or []
        if not calls:
            text = (response.text or '').strip()
            if not text:
                raise GeminiUnavailable('empty')
            return text
        contents.append(candidate.content)
        parts = []
        for call in calls:
            args = dict(call.args or {})
            result = run_tool(call.name, args, user=user)
            state['tool_calls'].append({'name': call.name, 'args': args})
            state['tool_results'].append({'name': call.name, 'args': args, 'result': result})
            state['product_ids'].extend(collect_product_ids(result))
            # Gửi kèm id của lời gọi để Gemini ghép đúng kết quả (bắt buộc với model mới)
            parts.append(types.Part(function_response=types.FunctionResponse(
                id=getattr(call, 'id', None), name=call.name, response={'result': result})))
        contents.append(types.Content(role='user', parts=parts))
    raise GeminiUnavailable('too_many_rounds')


PREFETCH_HEADER = ('[DỮ LIỆU CỬA HÀNG – hệ thống đã tra sẵn từ database cho câu hỏi này, không phải tin nhắn của khách. '
                   'Dùng làm căn cứ trả lời (giá, tồn kho, tương thích). Chỉ gọi thêm công cụ khi dữ liệu này chưa đủ.]')
PREFETCH_PRODUCT_FIELDS = ('id', 'name', 'quality', 'price', 'original_price', 'is_on_sale', 'stock_label',
                           'warranty_months', 'rating_avg', 'rating_count', 'compatibility_note', 'variants')


def compact_result(result: dict) -> dict:
    """Rút gọn kết quả tool trước khi gửi cho Gemini: ít chữ hơn -> trả lời nhanh hơn."""
    if not isinstance(result, dict):
        return result
    out = {k: v for k, v in result.items() if k != 'products'}
    products = []
    for p in (result.get('products') or [])[:6]:
        if isinstance(p, dict):
            item = {k: p[k] for k in PREFETCH_PRODUCT_FIELDS if k in p and p[k] not in ('', None, [])}
            if isinstance(item.get('variants'), list):
                item['variants'] = item['variants'][:8]
            products.append(item)
    if 'products' in result:
        out['products'] = products
    return out


def generate_reply(system_prompt: str, history: list[dict], user=None, force_tools: bool = False,
                   prefetched: list[dict] | None = None) -> dict:
    """history: [{'role': 'user'|'assistant', 'content': str}] (tin cuối là câu hỏi).

    prefetched: kết quả tool backend đã tra sẵn [{'name', 'args', 'result'}] -> gửi kèm câu hỏi, không ép gọi tool.
    Trả về {'reply', 'tool_calls': [...], 'product_ids': [...], 'tool_results': [...], 'price_retry': bool}.
    """
    from google.genai import types

    started = time.monotonic()
    deadline = started + settings.GEMINI_TOTAL_BUDGET_SECONDS
    client = _client()
    messages = [dict(m) for m in history]
    state = {'tool_calls': [], 'product_ids': [], 'tool_results': []}
    if prefetched:
        blocks = []
        for item in prefetched:
            state['tool_calls'].append({'name': item['name'], 'args': item.get('args', {})})
            state['tool_results'].append(item)
            state['product_ids'].extend(collect_product_ids(item.get('result')))
            blocks.append(json.dumps({'tool': item['name'], 'result': compact_result(item.get('result'))},
                                     ensure_ascii=False, separators=(',', ':')))
        messages[-1]['content'] = f"{messages[-1]['content']}\n\n{PREFETCH_HEADER}\n" + '\n'.join(blocks)
        force_tools = False  # Đã có dữ liệu thật -> không cần ép thêm 1 vòng gọi tool
    contents = [
        types.Content(role='user' if m['role'] == 'user' else 'model', parts=[types.Part.from_text(text=m['content'])])
        for m in messages
    ]
    # Giá khách tự nêu và giá trong các câu trả lời trước (đã kiểm tra) cũng được phép nhắc lại
    # (kèm system prompt vì có phí ship lấy từ cấu hình cửa hàng)
    known_texts = [m['content'] for m in history] + [system_prompt]

    text = _run_loop(client, system_prompt, contents, state, user, force_tools, deadline)
    bad = guard.unverified_prices(text, state['tool_results'], known_texts)
    price_retry = False
    if bad:
        price_retry = True
        logger.warning('Gemini trả giá không khớp dữ liệu tool: %s', sorted(bad))
        if deadline - time.monotonic() < 5:  # Không đủ thời gian viết lại -> trả lời bằng dữ liệu tool
            raise PriceMismatch(state)
        contents.append(types.Content(role='model', parts=[types.Part.from_text(text=text)]))
        warning = PRICE_WARNING.format(prices=', '.join(f'{p:,}'.replace(',', '.') + 'đ' for p in sorted(bad)))
        contents.append(types.Content(role='user', parts=[types.Part.from_text(text=warning)]))
        try:
            text = _run_loop(client, system_prompt, contents, state, user, False, deadline)
        except GeminiUnavailable:
            raise PriceMismatch(state)
        bad = guard.unverified_prices(text, state['tool_results'], known_texts)
        if bad:
            logger.warning('Gemini vẫn trả giá sai %s – dùng câu trả lời từ dữ liệu tool', sorted(bad))
            raise PriceMismatch(state)
    if settings.GEMINI_API_KEY and settings.GEMINI_API_KEY in text:  # Phòng hờ: không bao giờ lộ key
        text = 'Xin lỗi, mình không thể chia sẻ thông tin nội bộ của cửa hàng.'
    logger.info('Gemini trả lời trong %.1fs, %d lần tra dữ liệu', time.monotonic() - started, len(state['tool_calls']))
    return {'reply': text, 'price_retry': price_retry, **state}
