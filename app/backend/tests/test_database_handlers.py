import pytest
from unittest.mock import patch, MagicMock
from app.database import VectorDatabaseHandler, Document
from chromadb.api.models.Collection import Collection

@pytest.fixture
def vector_db():
    with patch('chromadb.PersistentClient') as mock_client_cls:
        handler = VectorDatabaseHandler()
        client_instance = mock_client_cls.return_value
        handler.client = client_instance
        mock_collection = MagicMock(spec=Collection)
        client_instance.get_or_create_collection.return_value = mock_collection
        yield handler

class TestVectorDatabaseHandler:
    def test_initialization(self, vector_db):
        assert vector_db.client is not None
        assert vector_db.ef is not None

    def test_get_query_collection(self, vector_db):
        collection = vector_db._get_query_collection("test")
        vector_db.client.get_or_create_collection.assert_called_with(
            name="test",
            embedding_function=vector_db.ef
        )
        assert collection == vector_db.client.get_or_create_collection.return_value

    def test_add_documents(self, vector_db):
        test_docs = ["doc1", "doc2"]
        test_embeddings = [[0.1, 0.2], [0.3, 0.4]]
        
        vector_db.add_documents(test_docs, test_embeddings)
        
        import hashlib
        expected_ids = [hashlib.sha256(doc.encode()).hexdigest()[:32] for doc in test_docs]
        collection = vector_db._get_write_collection()
        collection.upsert.assert_called_once_with(
            documents=test_docs,
            ids=expected_ids,
            embeddings=test_embeddings,
            metadatas=None,
        )

    def test_query_collection(self, vector_db):
        test_query = ["test query"]
        vector_db.query_collection(test_query, n_results=5)
        
        collection = vector_db._get_query_collection()
        collection.query.assert_called_once_with(
            query_texts=test_query,
            n_results=5
        )

    def test_search_success(self, vector_db):
        mock_results = {
            "documents": [["result1", "result2"]],
            "metadatas": [[{"source": "test1"}, {"source": "test2"}]]
        }
        vector_db._get_query_collection().query.return_value = mock_results
        
        results = vector_db.search("test", "context", top_k=2)
        
        assert len(results) == 2
        assert isinstance(results[0], Document)
        assert results[0].text == "result1"
        assert results[0].metadata["source"] == "test1"

    def test_search_no_results(self, vector_db):
        mock_results = {
            "documents": [[]],  # Empty list of documents in first result
            "metadatas": [[]]
        }
        vector_db._get_query_collection().query.return_value = mock_results
        
        results = vector_db.search("test", "context")
        assert results == []

    def test_search_exception_handling(self, vector_db):
        vector_db._get_query_collection().query.side_effect = Exception("Test error")
        with pytest.raises(Exception):
            vector_db.search("test", "context")
