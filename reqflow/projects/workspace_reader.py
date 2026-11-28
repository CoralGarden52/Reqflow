"""Read a group's bound repository through native file tools, without write tools."""
import hashlib
import json
from pathlib import PurePosixPath

from reqflow.tools.base import Tool
from reqflow.tools.builtin.file_tool import _NOISE_DIRS, BuiltinFileTool

from .library_tools import ProjectLibraryTools


class ProjectWorkspaceTools(Tool):
    def __init__(self, root, check_access):
        super().__init__(name="project_workspace_reader")
        self.files = ProjectLibraryTools(root)
        self.check_access = check_access
        self.sources = {}
        self.register(self.glob_project, concurrency_safe=True, is_read_only=True)
        self.register(self.read_project_file, concurrency_safe=True, is_read_only=True)
        self.register(self.grep_project, concurrency_safe=True, is_read_only=True)

    def _path(self, path):
        self.files._validate_path(path)
        resolved = self.files._resolve_path(path).resolve()
        relative = resolved.relative_to(self.files.library_root)
        for part in (part.casefold() for part in relative.parts):
            if part in _NOISE_DIRS or part.startswith(".env") or part.endswith((".pem", ".key", ".p12", ".pfx")):
                raise PermissionError("不能读取项目密钥、环境文件或依赖缓存。")
        return resolved

    async def glob_project(self, pattern: str = "*", path: str = ".") -> str:
        """List files in the bound repository. Use * for its root and **/*.py for source files."""
        normalized = PurePosixPath(pattern.replace("\\", "/"))
        if normalized.is_absolute() or ".." in normalized.parts or ":" in pattern:
            raise PermissionError("文件匹配范围不能超出绑定项目。")
        self.check_access()
        self._path(path)
        output = await BuiltinFileTool.glob(self.files, pattern, path)
        matches = []
        for match in json.loads(output):
            try:
                resolved = self._path(match)
            except PermissionError:
                continue
            matches.append(resolved.relative_to(self.files.library_root).as_posix())
        self.check_access()
        return json.dumps(matches, ensure_ascii=False)

    async def read_project_file(self, file_path: str, offset: int = 0, limit: int = 200) -> str:
        """Read bound project code or documentation with line numbers; returns a real source_ref for citations."""
        if not 1 <= limit <= 500 or offset < 0:
            raise ValueError("请使用非负行偏移，每次读取 1–500 行。")
        self.check_access()
        path = self._path(file_path)
        output = await self.files.read_file(str(path), offset=offset, limit=limit)
        self.check_access()
        relative = path.relative_to(self.files.library_root).as_posix()
        digest = hashlib.sha256((str(self.files.library_root) + "\n" + output).encode()).hexdigest()[:20]
        ref = f"code:{relative}:{digest}"
        source = {"ref": ref, "path": relative, "title": relative, "offset": offset, "limit": limit}
        self.sources[ref] = source
        return json.dumps({**source, "content": output}, ensure_ascii=False)

    async def grep_project(self, pattern: str, file_path: str, limit: int = 50) -> str:
        """Search one bound project text file. Locate candidates with glob_project, then read matching code before citing it."""
        self.check_access()
        path = self._path(file_path)
        if not path.is_file():
            raise ValueError("请先用 glob_project 查找文件，再对具体文件搜索。")
        if not 1 <= limit <= 100:
            raise ValueError("每次搜索应返回 1–100 条匹配。")
        output = await BuiltinFileTool.grep(self.files, pattern, str(path), limit=limit)
        self.check_access()
        return output
