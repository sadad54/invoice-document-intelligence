from app.parsers.base import ParsedPage, ProgressFn, no_progress
from app.parsers.detect import FileType, sniff


def parse_file(data: bytes, ftype: FileType, progress: ProgressFn = no_progress) -> list[ParsedPage]:
    """Route a file to its parser. Every parser raises DocError (never a raw exception) on bad input."""
    from app.parsers.image import parse_image
    from app.parsers.pdf import parse_pdf
    from app.parsers.spreadsheet import parse_spreadsheet

    if ftype.kind == "pdf":
        return parse_pdf(data, progress)
    if ftype.kind == "image":
        return parse_image(data, progress)
    return parse_spreadsheet(data, ftype.fmt, progress)


__all__ = ["FileType", "ParsedPage", "ProgressFn", "parse_file", "sniff"]
