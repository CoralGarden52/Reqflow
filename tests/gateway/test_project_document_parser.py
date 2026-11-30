"""Project ingestion preserves Docling output and surfaces conversion failures."""
import sys
from types import SimpleNamespace

import pytest

from reqflow.projects.document_parser import extract_document


def test_document_parser_preserves_docling_markdown(tmp_path, monkeypatch):
    path = tmp_path / "source.pdf"
    path.write_bytes(b"%PDF-1.4\nDocling input")
    markdown = "# 项目需求\n\n| 功能 | 状态 |\n| --- | --- |\n| 登录 | 已确认 |"

    def convert(source):
        assert str(source) == str(path)
        return SimpleNamespace(document=SimpleNamespace(export_to_markdown=lambda: markdown))

    monkeypatch.setitem(sys.modules, "docling", SimpleNamespace())
    monkeypatch.setitem(sys.modules, "docling.document_converter", SimpleNamespace(
        DocumentConverter=lambda: SimpleNamespace(convert=convert)))

    assert extract_document(path) == markdown
    assert path.read_bytes() == b"%PDF-1.4\nDocling input"


def test_document_parser_propagates_docling_failure(tmp_path, monkeypatch):
    path = tmp_path / "source.pdf"
    path.write_bytes(b"%PDF-1.4\nDocling input")

    def convert(source):
        raise RuntimeError("Docling layout extraction failed")

    monkeypatch.setitem(sys.modules, "docling", SimpleNamespace())
    monkeypatch.setitem(sys.modules, "docling.document_converter", SimpleNamespace(
        DocumentConverter=lambda: SimpleNamespace(convert=convert)))

    with pytest.raises(RuntimeError, match="Docling layout extraction failed"):
        extract_document(path)
