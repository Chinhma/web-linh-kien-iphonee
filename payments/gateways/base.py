from dataclasses import dataclass, field


@dataclass
class GatewayResult:
    """Kết quả đã chuẩn hóa từ cổng thanh toán (sau khi xác minh chữ ký)."""

    valid_signature: bool
    success: bool = False
    transaction_ref: str = ''
    amount: int = 0
    gateway_transaction_id: str = ''
    response_code: str = ''
    message: str = ''
    raw: dict = field(default_factory=dict)


class GatewayError(Exception):
    pass


class PaymentGateway:
    code = ''
    name = ''

    min_amount = 0  # Giới hạn số tiền mỗi giao dịch của cổng (VND). 0 = không giới hạn
    max_amount = 0

    def is_configured(self) -> bool:
        raise NotImplementedError

    def amount_error(self, amount) -> str:
        """Kiểm tra số tiền TRƯỚC khi chuyển khách sang cổng. Trả về thông báo lỗi thân thiện, '' nếu hợp lệ."""
        if not isinstance(amount, int) or isinstance(amount, bool):
            return 'Số tiền thanh toán không hợp lệ.'
        if self.min_amount and amount < self.min_amount:
            return self.limit_message()
        if self.max_amount and amount > self.max_amount:
            return self.limit_message()
        return ''

    def limit_message(self) -> str:
        return 'Số tiền không nằm trong giới hạn của cổng thanh toán.'

    def create_payment(self, payment, request) -> str:
        """Tạo yêu cầu thanh toán, trả về URL chuyển hướng khách tới cổng."""
        raise NotImplementedError

    def verify_return(self, params: dict) -> GatewayResult:
        raise NotImplementedError

    def handle_ipn(self, params: dict):
        """Xử lý IPN, trả về (GatewayResult, response cho cổng)."""
        raise NotImplementedError


class CODGateway(PaymentGateway):
    code = 'cod'
    name = 'Thanh toán khi nhận hàng (COD)'

    def is_configured(self) -> bool:
        return True
