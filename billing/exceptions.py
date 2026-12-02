from rest_framework.exceptions import APIException


class InvalidSale(APIException):
    status_code = 400
    default_detail = "Invalid sale."
    default_code = "invalid_sale"