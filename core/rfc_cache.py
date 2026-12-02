"""Run-local reuse of exact queries against one immutable RFC index."""

from collections import OrderedDict
from collections.abc import Iterable, Iterator
from concurrent.futures import Future, ThreadPoolExecutor
from contextlib import contextmanager
from threading import Lock

from langchain_core.callbacks import CallbackManagerForRetrieverRun
from langchain_core.documents import Document
from langchain_core.retrievers import BaseRetriever
from pydantic import Field, PrivateAttr


class QueryCachedRetriever(BaseRetriever):
    delegate: BaseRetriever
    max_queries: int = Field(default=128, ge=1)
    _cache: OrderedDict[str, list[Document]] = PrivateAttr(default_factory=OrderedDict)
    _pending: dict[str, Future[list[Document] | None]] = PrivateAttr(default_factory=dict)
    _lock: Lock = PrivateAttr(default_factory=Lock)

    def _lookup(
        self, query: str, *, speculative: bool,
        run_manager: CallbackManagerForRetrieverRun | None = None,
    ) -> list[Document] | None:
        with self._lock:
            if query in self._cache:
                self._cache.move_to_end(query)
                return self._cache[query]
            pending = self._pending.get(query)
            if pending is None:
                pending = Future()
                self._pending[query] = pending
                owner = True
            else:
                owner = False
        if not owner:
            return None if speculative else pending.result()

        try:
            config = {"callbacks": run_manager.get_child()} if run_manager else None
            docs = self.delegate.invoke(query, config=config)
            snapshot = [doc.model_copy(deep=True) for doc in docs]
        except BaseException as error:
            with self._lock:
                del self._pending[query]
                if speculative:
                    # A live reader must get an ordinary lookup after a failed warmup.
                    pending.set_result(None)
                else:
                    pending.set_exception(error)
            raise

        with self._lock:
            self._cache[query] = snapshot
            if len(self._cache) > self.max_queries:
                self._cache.popitem(last=False)
            del self._pending[query]
            pending.set_result(snapshot)
        return snapshot

    def _get_relevant_documents(
        self, query: str, *, run_manager: CallbackManagerForRetrieverRun,
    ) -> list[Document]:
        while True:
            docs = self._lookup(query, speculative=False, run_manager=run_manager)
            if docs is not None:
                return [doc.model_copy(deep=True) for doc in docs]

    @contextmanager
    def warm_queries(self, queries: Iterable[str]) -> Iterator[None]:
        """Use idle time during shared-model generation, without editing agent input."""
        executor = ThreadPoolExecutor(max_workers=2)
        try:
            for query in list(dict.fromkeys(queries))[:self.max_queries]:
                executor.submit(self._lookup, query, speculative=True)
            yield
        finally:
            # The family workers can claim any unstarted lookup themselves.
            executor.shutdown(wait=False, cancel_futures=True)
