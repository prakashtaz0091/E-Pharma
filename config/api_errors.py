import logging

from django.db import IntegrityError
from django.http import JsonResponse
from rest_framework.exceptions import APIException, ValidationError
from rest_framework.views import exception_handler as drf_exception_handler

logger = logging.getLogger(__name__)


class Conflict(APIException):
    status_code = 409
    default_detail = "This record is referenced by other data and cannot be deleted."
    default_code = "conflict"


# Used when the exception itself carries no string code (e.g. Django's Http404).
STATUS_CODES = {
    400: "bad_request",
    401: "not_authenticated",
    403: "permission_denied",
    404: "not_found",
    405: "method_not_allowed",
    409: "conflict",
    415: "unsupported_media_type",
    429: "throttled",
}


def exception_handler(exc, context):
    """Every error is {"detail", "code"}, except field validation errors,
    which keep DRF's {"field": [messages]} shape."""
    if isinstance(exc, IntegrityError):
        # A constraint the service layer did not catch first (e.g. a unique race).
        logger.warning("IntegrityError in %s: %s", context.get("view"), exc)
        exc = Conflict("The request conflicts with existing data.")

    response = drf_exception_handler(exc, context)
    if response is None:
        return None  # unhandled: Django turns it into a 500

    if isinstance(exc, ValidationError):
        if isinstance(response.data, list):
            response.data = {"non_field_errors": response.data}
        return response

    data = response.data if isinstance(response.data, dict) else {}
    codes = exc.get_codes() if isinstance(exc, APIException) else None
    fallback = codes if isinstance(codes, str) else STATUS_CODES.get(response.status_code, "error")
    response.data = {
        "detail": str(data.get("detail", "Error.")),
        "code": str(data.get("code", fallback)),  # simplejwt supplies its own code
    }
    return response


def not_found(request, exception=None):
    return JsonResponse({"detail": "Not found.", "code": "not_found"}, status=404)


def server_error(request, *args, **kwargs):
    return JsonResponse(
        {"detail": "Internal server error.", "code": "server_error"}, status=500
    )