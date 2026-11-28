"""Use native file tools with a hard per-project read boundary."""
import os
from pathlib import Path, PurePosixPath

from reqflow.agent.config import SandboxConfig
from reqflow.tools.builtin.file_tool import BuiltinFileTool


class ProjectLibraryTools(BuiltinFileTool):
    def __init__(self, root):
        self.library_root = Path(root).resolve()
        self.read_paths = set()
        super().__init__(work_dir=str(self.library_root), sandbox_config=SandboxConfig(enabled=True))
        self.functions = {name: function for name, function in self.functions.items() if name in {"read_file", "glob", "grep"}}

    def _validate_path(self, path, *, root=None):
        resolved = self._resolve_path(path, root=root).resolve()
        if not resolved.is_relative_to(self.library_root):
            raise PermissionError("只能读取当前项目的文档与 Wiki。")
        return super()._validate_path(path, root=root)

    async def read_file(self, file_path: str, offset: int = 0, limit: int = 500, work_dir: str = "", *, tail: int | None = None) -> str:
        """Read project text with 0-based offset and line limit; cite only files actually read."""
        output = await super().read_file(file_path, offset, limit, work_dir, tail=tail)
        if limit > 0:
            self.read_paths.add(self._resolve_path(file_path, root=self._call_root(work_dir)).resolve().relative_to(self.library_root).as_posix())
        return output

    def _validate_search(self, path):
        self._validate_path(path)
        for directory, folders, files in os.walk(self._resolve_path(path), followlinks=False):
            for name in folders + files:
                target = Path(directory) / name
                if target.is_symlink() or (hasattr(target, "is_junction") and target.is_junction()):
                    self._validate_path(str(target))

    async def glob(self, pattern: str, path: str = ".") -> str:
        """Find files within this project's document and wiki snapshot."""
        normalized = pattern.replace("\\", "/")
        if PurePosixPath(normalized).is_absolute() or ".." in PurePosixPath(normalized).parts or ":" in pattern:
            raise PermissionError("文件匹配范围不能超出当前项目。")
        self._validate_search(path)
        return await super().glob(pattern, path)

    async def grep(self, pattern: str, path: str = ".", *, limit: int = 100) -> str:
        """Search project text using a regular expression, with a bounded number of matching lines."""
        self._validate_search(path)
        return await super().grep(pattern, path, limit=limit)


async def query_library(store, project_id, account_id, action, path, query, offset, limit):
    import asyncio
    import re

    store.library_access(project_id, account_id)
    root = await asyncio.to_thread(store.export_library, project_id)
    tools = ProjectLibraryTools(root)
    if action == "glob":
        output = await tools.glob(query or "**/*.md", path)
    elif action == "grep":
        if not query:
            raise ValueError("请输入搜索内容。")
        output = await tools.grep(re.escape(query), path, limit=limit)
    else:
        output = await tools.read_file(path, offset=offset, limit=limit)
    # Recheck membership after I/O so revoked access cannot return document contents.
    store.library_access(project_id, account_id)
    return {"output": output.replace(str(root).replace("\\", "\\\\"), ".").replace(str(root), "."), "action": action, "path": path}
