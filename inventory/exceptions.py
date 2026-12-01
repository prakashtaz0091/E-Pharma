from rest_framework.exceptions import APIException

from config.api_errors import Conflict


class InsufficientStock(Conflict):
    default_detail = "Insufficient stock."
    default_code = "insufficient_stock"


class InvalidStockOperation(APIException):
    status_code = 400
    default_detail = "Invalid stock operation."
    default_code = "invalid_stock_operation"