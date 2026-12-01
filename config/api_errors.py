from rest_framework.exceptions import APIException


class Conflict(APIException):
    status_code = 409
    default_detail = "This record is referenced by other data and cannot be deleted."
    default_code = "conflict"