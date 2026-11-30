"""Normalize uploaded documents with the shared Docling-backed converters."""
import json
import zipfile

from reqflow.utils.markdown_converter import DocxConverter, HtmlConverter, PdfConverter, PptxConverter, XlsxConverter

from .library import MAX_TEXT
from .models import ProjectError

_CONVERTERS = {
    ".pdf": PdfConverter,
    ".docx": DocxConverter,
    ".xlsx": XlsxConverter,
    ".pptx": PptxConverter,
    ".html": HtmlConverter,
    ".htm": HtmlConverter,
}


def extract_document(path):
    extension = path.suffix.lower()
    if extension in (".txt", ".md", ".markdown", ".csv", ".json"):
        data = path.read_bytes()
        try:
            content = data.decode("utf-8-sig")
        except UnicodeDecodeError:
            try:
                content = data.decode("gb18030")
            except UnicodeDecodeError as exc:
                raise ProjectError("文本编码无法识别，请转换为 UTF-8 后重新上传。") from exc
        if "\x00" in content:
            raise ProjectError("文件包含二进制内容，不能作为文本读取。")
        if extension == ".json":
            content = "```json\n" + json.dumps(json.loads(content), ensure_ascii=False, indent=2) + "\n```"
    else:
        if extension in (".docx", ".xlsx", ".pptx"):
            with zipfile.ZipFile(path) as archive:
                if len(archive.infolist()) > 5000 or sum(item.file_size for item in archive.infolist()) > 100 * 1024 * 1024:
                    raise ProjectError("Office 文档解压后过大，请拆分后上传。")
        try:
            content = _CONVERTERS[extension]().convert(str(path), file_extension=extension).text_content
        except ImportError as exc:
            raise ProjectError('缺少 Docling 文档解析依赖，请在 ReqFlow 环境安装 python -m pip install -e ".[documents]"。') from exc
    if not content or not content.strip():
        raise ProjectError("未提取到可读文字。扫描 PDF 或图片请先进行 OCR 后再上传。")
    if len(content) > MAX_TEXT:
        raise ProjectError("解析文本超过 200 万字符，请拆分文档后上传。")
    return content
