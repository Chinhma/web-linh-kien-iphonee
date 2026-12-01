from .bank import BankTransferGateway
from .base import CODGateway, GatewayError, GatewayResult, PaymentGateway
from .momo import MoMoGateway
from .vnpay import VNPayGateway

GATEWAYS = {'cod': CODGateway(), 'vnpay': VNPayGateway(), 'momo': MoMoGateway(), 'bank_transfer': BankTransferGateway()}


def get_gateway(method: str) -> PaymentGateway:
    return GATEWAYS[method]


__all__ = ['GATEWAYS', 'get_gateway', 'GatewayError', 'GatewayResult', 'PaymentGateway']
