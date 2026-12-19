from enum import StrEnum


class ErrorCode(StrEnum):
    CORRUPT = "CORRUPT"
    ENCRYPTED = "ENCRYPTED"
    UNSUPPORTED = "UNSUPPORTED"
    EMPTY = "EMPTY"
    TOO_LARGE = "TOO_LARGE"
    OCR_FAILED = "OCR_FAILED"
    LLM_TIMEOUT = "LLM_TIMEOUT"
    LLM_ERROR = "LLM_ERROR"
    LLM_NOT_CONFIGURED = "LLM_NOT_CONFIGURED"
    INTERNAL = "INTERNAL"


# Errors worth retrying: the same input may succeed a second time.
RETRYABLE = {ErrorCode.LLM_TIMEOUT, ErrorCode.LLM_ERROR, ErrorCode.INTERNAL}


class DocError(Exception):
    """A typed, user-facing processing error. Raised by parsers and extractors, never crashes a worker."""

    def __init__(self, code: ErrorCode, message: str):
        super().__init__(f"{code}: {message}")
        self.code = code
        self.message = message

    @property
    def retryable(self) -> bool:
        return self.code in RETRYABLE
