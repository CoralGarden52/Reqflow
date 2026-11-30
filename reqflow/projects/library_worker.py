"""Resume document parsing and wiki compilation after a gateway restart."""
import asyncio

from reqflow.security.redact import redact_sensitive_text
from reqflow.utils.log import logger

from .document_parser import extract_document
from .wiki_compiler import WikiCompiler
from .wiki_query import WikiQueryRunner


class ProjectLibraryWorker:
    def __init__(self, store, compiler=None):
        self.store = store
        self.compiler = compiler or WikiCompiler(store)
        self.task = None
        self.parses = {}
        self.compilations = {}
        self.queries = {}
        self.query_runner = WikiQueryRunner(store)

    def start(self):
        self.store.recover_library()
        self.task = asyncio.create_task(self.run())

    async def close(self):
        tasks = [*self.parses.values(), *self.compilations.values(), *self.queries.values(),
                 *([self.task] if self.task else [])]
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        self.task = None

    async def run(self):
        while True:
            try:
                if len(self.parses) < 2:
                    document = self.store.claim_document()
                    if document:
                        task = asyncio.create_task(self.parse(document))
                        document_id = document["document_id"]
                        self.parses[document_id] = task
                        task.add_done_callback(lambda _, did=document_id: self.parses.pop(did, None))
                # Different projects may compile concurrently; one project remains serial.
                if len(self.compilations) < 2:
                    job = self.store.claim_wiki_job(exclude=self.compilations, settle_seconds=5)
                    if job:
                        project_id = job["project_id"]
                        task = asyncio.create_task(self.compile(job))
                        self.compilations[project_id] = task
                        task.add_done_callback(lambda _, pid=project_id: self.compilations.pop(pid, None))
                if len(self.queries) < 2:
                    query = self.store.claim_wiki_query()
                    if query:
                        task = asyncio.create_task(self.answer(query))
                        self.queries[query["query_id"]] = task
                        task.add_done_callback(lambda _, qid=query["query_id"]: self.queries.pop(qid, None))
            except asyncio.CancelledError:
                raise
            except Exception:
                logger.exception("Project library worker failed; pending records remain durable")
            await asyncio.sleep(1)

    async def parse(self, document):
        path = self.store.document_path(document)
        try:
            text = await asyncio.wait_for(asyncio.to_thread(extract_document, path), timeout=120)
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            self.store.finish_document(document["document_id"], error=redact_sensitive_text(f"{type(exc).__name__}: {exc}")[:4000])
        else:
            self.store.finish_document(document["document_id"], content=text)

    async def compile(self, job):
        try:
            result = await self.compiler.compile(job)
            self.store.finish_wiki_job(job["job_id"], result=result)
            await asyncio.to_thread(self.store.export_library, job["project_id"])
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            self.store.finish_wiki_job(job["job_id"], error=redact_sensitive_text(f"{type(exc).__name__}: {exc}")[:4000])

    async def answer(self, query):
        try:
            result = await self.query_runner.answer(query)
            self.store.library_access(query["project_id"], query["account_id"])
            self.store.finish_wiki_query(query, result)
            await asyncio.to_thread(self.store.export_library, query["project_id"])
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            self.store.finish_wiki_query(query, error=redact_sensitive_text(f"{type(exc).__name__}: {exc}")[:4000])

