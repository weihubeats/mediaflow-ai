"""统一业务错误。API 层捕获 MediaflowError 转成 JSON 响应。"""

from __future__ import annotations


class MediaflowError(Exception):
    """业务错误基类。"""

    status_code = 500
    code = "internal_error"

    def __init__(self, message: str, *, code: str | None = None):
        super().__init__(message)
        self.message = message
        if code:
            self.code = code


class NotFoundError(MediaflowError):
    status_code = 404
    code = "not_found"


class AlreadyExistsError(MediaflowError):
    status_code = 409
    code = "already_exists"


class ValidationError(MediaflowError):
    status_code = 422
    code = "validation_error"


class InvalidStateError(MediaflowError):
    status_code = 409
    code = "invalid_state"


class StorageError(MediaflowError):
    status_code = 500
    code = "storage_error"


class ExternalServiceError(MediaflowError):
    status_code = 502
    code = "external_service_error"


class ProviderTransientError(ExternalServiceError):
    """可重试的模型调用失败（网络中断/超时/429/5xx），与配置错误区分开。"""

    status_code = 503
    code = "provider_transient_error"


class PublishOutcomeUnknownError(ExternalServiceError):
    """外部发布请求超时/服务端异常：平台可能已接收，结果未知，禁止自动重试。"""

    status_code = 504
    code = "publish_outcome_unknown"
