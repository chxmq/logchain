"""Chroma-backed vector store used by the research experiments.

The web service does not use this module: it keeps documentation and
embeddings in its own tenant-scoped store (``app.pipeline.docstore``).  The
classes here are kept, unchanged in behaviour, because the experiment scripts
import them directly.  ``chromadb`` and ``requests`` come from the
``research`` dependency extra.
"""

import chromadb
from chromadb.utils.embedding_functions import EmbeddingFunction
from dataclasses import dataclass
from concurrent.futures import ThreadPoolExecutor, as_completed
import hashlib
import requests
import logging
from app.config import OLLAMA_HOST, EMBEDDING_MODEL, CHROMADB_PATH, OLLAMA_TIMEOUT, OLLAMA_HEADERS

logger = logging.getLogger(__name__)

@dataclass
class Document:
    text: str
    metadata: dict

class OllamaEmbeddingFunction(EmbeddingFunction):
    """Custom Ollama embedding function for ChromaDB."""
    def __init__(self, model_name: str, url: str):
        self.model_name = model_name
        self.url = url

    def __call__(self, input: list[str]) -> list[list[float]]:
        """Generate embeddings for a list of texts using parallel requests.

        Validates dimension as results stream in via ``as_completed`` so we
        bail on mismatch as soon as we have evidence — instead of paying
        for every embedding before raising.
        """
        def _embed_single(text: str) -> list[float]:
            response = requests.post(
                self.url,
                json={"model": self.model_name, "prompt": text},
                timeout=OLLAMA_TIMEOUT,
                headers=OLLAMA_HEADERS or None,
            )
            response.raise_for_status()
            body = response.json()
            if "embedding" not in body:
                raise ValueError("Ollama response did not include 'embedding'")
            embedding = body["embedding"]
            if not isinstance(embedding, list) or not embedding:
                raise ValueError("Invalid embedding payload from Ollama")
            return embedding

        embeddings: list[list[float] | None] = [None] * len(input)
        expected_dim: int | None = None
        with ThreadPoolExecutor(max_workers=8) as executor:
            futures = {executor.submit(_embed_single, text): i for i, text in enumerate(input)}
            for future in as_completed(futures):
                idx = futures[future]
                try:
                    emb = future.result()
                except Exception as e:
                    raise RuntimeError(f"Embedding generation failed for input index {idx}: {e}") from e
                if expected_dim is None:
                    expected_dim = len(emb)
                elif len(emb) != expected_dim:
                    raise ValueError(
                        f"Embedding dimension mismatch at index {idx}: {len(emb)} != {expected_dim}"
                    )
                embeddings[idx] = emb
        # mypy: embeddings is fully populated here because every index was
        # written before the loop terminated.
        return [e for e in embeddings if e is not None]

class VectorDatabaseHandler:
    def __init__(self):
        try:
            self.client = chromadb.PersistentClient(
                path=CHROMADB_PATH,
                settings=chromadb.Settings(
                    anonymized_telemetry=False
                )
            )
                
            self.ef = OllamaEmbeddingFunction(
                model_name=EMBEDDING_MODEL,
                url=f"{OLLAMA_HOST}/api/embeddings",
            )
            
        except Exception as e:
            raise ConnectionError(
                f"Failed to initialize ChromaDB at persist directory. "
                f"Error: {str(e)}"
            ) from e
    
    def _get_query_collection(self, name: str = "docs"):
        return self.client.get_or_create_collection(
            name=name,
            embedding_function=self.ef,
        )

    def get_collection(self, name: str = "docs"):
        """Public query collection accessor used by health checks and callers."""
        return self._get_query_collection(name=name)

    def _get_write_collection(self, name: str = "docs"):
        return self.client.get_or_create_collection(name=name)

    def add_documents(
        self,
        documents: list[str],
        embeddings: list[list[float]],
        ids: list[str] | None = None,
        metadatas: list[dict] | None = None,
    ):
        collection = self._get_write_collection()
        if ids is None:
            ids = [hashlib.sha256(doc.encode()).hexdigest()[:32] for doc in documents]
        collection.upsert(
            documents=documents,
            ids=ids,
            embeddings=embeddings,
            metadatas=metadatas,
        )
    
    def query_collection(self, query_texts: list[str], n_results: int = 3):
        collection = self._get_query_collection()
        return collection.query(
            query_texts=query_texts,
            n_results=n_results
        )

    def search(self, query: str, context: str, top_k: int = 5) -> list[Document]:
        """Search implementation using text query"""
        collection = self._get_query_collection()
        query_text = f"{query}\nContext: {context}"
        results = collection.query(
            query_texts=[query_text],
            n_results=top_k,
            include=["documents", "metadatas"],
        )
        if not results or not isinstance(results, dict):
            return []
        documents = results.get("documents", [[]])
        metadatas = results.get("metadatas", [[]])
        if not documents or not documents[0]:
            return []
        # ChromaDB returns parallel lists with the same length: documents[0]
        # is the first query's matches, metadatas[0] is the corresponding
        # metadata.  ``strict=True`` would catch any future shape regression.
        first_metas = metadatas[0] if metadatas and metadatas[0] else [None] * len(documents[0])
        return [
            Document(text=doc, metadata=meta if meta else {"source": "unknown"})
            for doc, meta in zip(documents[0], first_metas)
        ]
